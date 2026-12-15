"""Single-writer service exposed via a local Unix socket."""

from __future__ import annotations

import base64
import fcntl
import hmac
import json
import logging
import os
import secrets
import signal
import socketserver
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
from pathlib import Path, PurePosixPath
from uuid import uuid4

import yaml

from .common import (ROOT, PlatformError, digest, encode, file_hash, now, read_json,
                     sync_directory, write_json)
from .evaluate import freeze_evaluation
from .preflight import report_for
from .store import Store

MAX_REQUEST = 64 * 1024
MAX_DOWNLOAD = 32 * 1024 * 1024
LOG = logging.getLogger(__name__)


def _required(body: dict, name: str) -> str:
    value = body.get(name)
    if not isinstance(value, str) or not value or len(value) > 256:
        raise PlatformError("INVALID_REQUEST", f"Required string: {name}")
    return value


class Platform:
    def __init__(self, state: Path, config: dict) -> None:
        self.state = state
        self.store = Store(state / "platform.sqlite3", config["project_id"],
                           config["evaluation_attempt_limit"])
        self.config = config
        self.executor = ThreadPoolExecutor(max_workers=config.get("max_workers", 2))
        self.evidence = state / "evidence"
        self.quarantine = state / "quarantine"
        self.reports = state / "preflight"
        for path in (self.evidence, self.quarantine, self.reports):
            path.mkdir(exist_ok=True)
        self._recover()
        for attempt in self.store.pending("queued"):
            self.executor.submit(self._execute, attempt)

    def close(self) -> None:
        self.executor.shutdown(wait=True)

    def _authorize(self, principal: str, profile: dict, operation: str,
                   sample: str | None = None) -> None:
        configured = self.config.get("worker_profiles", [])
        is_development = profile["visibility"] == "development"
        allowed = is_development and (principal == "operator" or profile["profile_id"] in configured)
        if sample is not None and sample != profile["sample_plan_id"]:
            allowed = False
        if not allowed:
            self.store.record_access(operation, principal, sample or profile["profile_id"], False)
            raise PlatformError("VISIBILITY_DENIED", "Sample or profile is outside caller scope", 403)

    def _profile(self, body: dict, principal: str, operation: str) -> dict:
        profile_id = _required(body, "profile_id")
        try:
            profile = self.config["profiles"][profile_id]
        except KeyError as exc:
            raise PlatformError("NOT_FOUND", "Profile not found", 404) from exc
        profile = {**profile, "profile_id": profile_id}
        if body.get("scenario_version_id", profile["scenario_version_id"]) != profile["scenario_version_id"]:
            raise PlatformError("INVALID_SCENARIO", "Scenario does not match frozen profile", 422)
        self._authorize(principal, profile, operation, body.get("sample_segment_ref"))
        return profile

    def call(self, operation: str, body: dict, principal: str) -> dict:
        if body.get("project_id", self.store.project_id) != self.store.project_id:
            raise PlatformError("NOT_FOUND", "Project not found", 404)
        if operation == "preflight":
            profile = self._profile(body, principal, operation)
            report = report_for(profile)
            report_id = str(uuid4())
            write_json(self.reports / f"{report_id}.json", report)
            return {"preflight_report_id": report_id, **report}
        if operation in ("evaluate_factor", "evaluate_strategy", "replay"):
            return self._submit(operation, body, principal)
        if operation == "get_job":
            job = self.store.job(_required(body, "job_id"))
            self._authorize(principal, json.loads(job["spec"])["profile"], operation)
            return self._job_response(job)
        if operation == "get_evidence":
            return self._read_evidence(body, principal)
        if operation == "budget" and principal == "operator":
            return self.store.budget()
        raise PlatformError("NOT_FOUND", "Unknown operation", 404)

    def _submit(self, operation: str, body: dict, principal: str) -> dict:
        key = _required(body, "idempotency_key")
        request_hash = digest(body)
        replay_experiment = None
        if operation == "replay":
            if principal != "operator":
                raise PlatformError("VISIBILITY_DENIED", "Replay requires operator scope", 403)
            replay_experiment = _required(body, "experiment_id")
            frozen = json.loads(self.store.experiment(replay_experiment))
        else:
            profile = self._profile(body, principal, operation)
        existing = self.store.existing(operation, key, request_hash)
        if existing:
            return self._job_response(self.store.job(existing), reused=True)
        if replay_experiment is None:
            kind = "factor" if operation == "evaluate_factor" else "strategy"
            frozen = freeze_evaluation(profile, kind, body.get("candidate", {}))
        attempt, reused = self.store.submit(operation, key, request_hash, frozen, replay_experiment)
        if not reused:
            self.executor.submit(self._execute, attempt)
        return self._job_response(self.store.job(attempt), reused=reused)

    def _job_response(self, job: dict, reused: bool = False) -> dict:
        spec = json.loads(job["spec"])
        error = {"code": job["error_code"], "message": job["message"],
                 "retryable": job["state"] in ("timed_out", "lost"), "evidence_refs": []}
        response = {
            "project_id": self.store.project_id, "experiment_id": job["experiment_id"],
            "candidate_version_id": job["candidate_version_id"], "job_id": job["id"],
            "attempt_id": job["id"], "attempt_status": job["state"], "purpose": job["purpose"],
            "result_id": job["result_id"], "fingerprint": job["fingerprint"], "reused": reused,
            "scenario_version_id": spec["profile"]["scenario_version_id"],
            "sample_plan_id": spec["profile"]["sample_plan_id"],
            "policy_version_id": spec["profile"]["policy_version_id"],
            "error": error if job["error_code"] else None,
        }
        if job["result_id"]:
            response["result"] = json.loads(job["metrics"])
            response["artifacts"] = self.store.artifacts(job["result_id"])
        return response

    def _read_evidence(self, body: dict, principal: str) -> dict:
        artifact_id = _required(body, "artifact_id")
        entry = self.store.artifact(artifact_id)
        self._authorize(principal, json.loads(entry["spec"])["profile"], "get_evidence")
        path = self.evidence / entry["experiment_id"] / entry["attempt_id"] / entry["relative_path"]
        if not path.is_file() or path.is_symlink():
            raise PlatformError("EVIDENCE_INCOMPLETE", "Artifact is missing or corrupt", 409)
        content = path.read_bytes() if path.stat().st_size <= MAX_DOWNLOAD else None
        if content is None:
            raise PlatformError("EVIDENCE_TOO_LARGE", "Use the local evidence directory", 413)
        if sha256(content).hexdigest() != entry["sha256"]:
            raise PlatformError("EVIDENCE_INCOMPLETE", "Artifact is missing or corrupt", 409)
        self.store.record_access("get_evidence", principal, artifact_id, True)
        return {"artifact_id": artifact_id, "sha256": entry["sha256"],
                "relative_path": entry["relative_path"], "content_base64": base64.b64encode(content).decode()}

    def _directory(self, job: dict) -> Path:
        return self.evidence / job["experiment_id"] / job["id"]

    def _execute(self, attempt_id: str) -> None:
        if not self.store.claim(attempt_id):
            return
        job = self.store.job(attempt_id)
        final = self._directory(job)
        staging = final.with_suffix(".staging")
        request = final.with_suffix(".request")
        spec = json.loads(job["spec"])
        try:
            final.parent.mkdir(exist_ok=True)
            sync_directory(self.evidence)
            staging.mkdir()
            write_json(request, spec)
            with (staging / "run.log").open("wb") as log:
                code = self._run_process(request, staging, log, spec["timeout_seconds"])
            if code != 0:
                self._quarantine(staging)
                self.store.finish(job, state="failed",
                                  error=("EXECUTION_FAILED", f"Evaluator exit code {code}. See local quarantine."))
                return
            self._seal(job, spec, staging)
            os.replace(staging, final)
            sync_directory(final.parent)
        except subprocess.TimeoutExpired:
            self._quarantine(staging)
            self.store.finish(job, state="timed_out", error=("EXECUTION_TIMEOUT", "Evaluation timed out"))
            return
        except Exception:
            LOG.exception("Evaluator setup or publication failed for %s", attempt_id)
            if final.exists():
                return  # The sealed directory remains pending recovery.
            self._quarantine(staging)
            self.store.finish(job, state="failed",
                              error=("EXECUTION_FAILED", "Evaluator setup or publication failed"))
            return
        finally:
            request.unlink(missing_ok=True)
        try:
            accepted = self._verify(job, final)
        except (OSError, ValueError, KeyError, TypeError):
            LOG.exception("Published artifact verification failed for %s", attempt_id)
            self._quarantine(final)
            self.store.finish(job, state="failed",
                              error=("EVIDENCE_INCOMPLETE", "Published evidence failed verification"))
            return
        try:
            self.store.finish(job, accepted)
        except Exception:
            LOG.exception("Result pending recovery for %s", attempt_id)

    @staticmethod
    def _run_process(request: Path, staging: Path, log, timeout: int) -> int:
        env = {"PATH": os.environ.get("PATH", os.defpath), "LANG": "C.UTF-8", "TZ": "Asia/Shanghai",
               "PYTHONPATH": str(ROOT / "src"), "PYTHONHASHSEED": "0",
               "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "PYTHONUNBUFFERED": "1"}
        command = [sys.executable, "-m", "factorlab.platform.evaluate", str(request), str(staging),
                   str(os.getpid())]
        with subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
                              start_new_session=True) as child:
            try:
                return child.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()
                raise

    def _seal(self, job: dict, spec: dict, staging: Path) -> None:
        outputs = []
        for path in sorted(staging.rglob("*")):
            if path.is_symlink():
                raise ValueError("Symlink in evidence directory")
            if path.is_file():
                with path.open("rb") as stream:
                    os.fsync(stream.fileno())
                outputs.append({"artifact_id": str(uuid4()), "path": path.relative_to(staging).as_posix(),
                                "size": path.stat().st_size, "sha256": file_hash(path)})
        for directory in sorted((path for path in staging.rglob("*") if path.is_dir()), reverse=True):
            sync_directory(directory)
        manifest = {"schema_version": 1, "project_id": self.store.project_id,
                    "experiment_id": job["experiment_id"], "attempt_id": job["id"],
                    "fingerprint": job["fingerprint"], "result_id": str(uuid4()),
                    "manifest_artifact_id": str(uuid4()), "started_at": job["started_at"],
                    "finished_at": now(), "outputs": outputs,
                    "definition": {k: v for k, v in spec.items() if k != "panel_path"},
                    "command": ["python", "-m", "factorlab.platform.evaluate"],
                    "execution_scope": "precomputed_panel",
                    "sample_visibility": "development"}
        write_json(staging / "manifest.json", manifest)
        sync_directory(staging)

    @staticmethod
    def _verify(job: dict, directory: Path) -> dict:
        manifest_path = directory / "manifest.json"
        if directory.is_symlink() or manifest_path.is_symlink():
            raise ValueError("Symlink in sealed evidence")
        manifest = read_json(manifest_path)
        spec = json.loads(job["spec"])
        if manifest["definition"] != {k: v for k, v in spec.items() if k != "panel_path"}:
            raise ValueError("Manifest definition mismatch")
        for field, expected in (("attempt_id", job["id"]), ("experiment_id", job["experiment_id"]),
                                ("fingerprint", job["fingerprint"])):
            if manifest[field] != expected:
                raise ValueError(f"Manifest {field} mismatch")
        seen = set()
        for entry in manifest["outputs"]:
            relative = PurePosixPath(entry["path"])
            if relative.is_absolute() or ".." in relative.parts or relative in seen:
                raise ValueError("Invalid manifest path")
            seen.add(relative)
            path = directory / relative
            if (not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(directory)
                    or path.stat().st_size != entry["size"] or file_hash(path) != entry["sha256"]):
                raise ValueError(f"Corrupt artifact {relative}")
        if PurePosixPath("metrics.json") not in seen:
            raise ValueError("Missing metrics")
        manifest_sha = file_hash(manifest_path)
        artifacts = [*manifest["outputs"], {"artifact_id": manifest["manifest_artifact_id"],
                                             "path": "manifest.json", "sha256": manifest_sha}]
        return {"result_id": manifest["result_id"], "manifest_sha256": manifest_sha,
                "artifacts": artifacts, "metrics": read_json(directory / "metrics.json")}

    def _quarantine(self, directory: Path) -> None:
        if directory.exists():
            destination = self.quarantine / f"{directory.name}-{uuid4().hex[:8]}"
            os.replace(directory, destination)
            sync_directory(destination.parent)
            sync_directory(directory.parent)

    def _recover(self) -> None:
        for attempt in self.store.pending("running"):
            job = self.store.job(attempt)
            final = self._directory(job)
            staging = final.with_suffix(".staging")
            source = final if final.exists() else staging
            try:
                result = self._verify(job, source)
            except (OSError, ValueError, KeyError, TypeError):
                self._quarantine(final)
                self._quarantine(staging)
                self.store.finish(job, state="lost",
                                  error=("ATTEMPT_LOST", "Interrupted evaluator has no intact sealed result"))
            else:
                if source == staging:
                    os.replace(staging, final)
                    sync_directory(final.parent)
                self.store.finish(job, result)
            final.with_suffix(".request").unlink(missing_ok=True)


class UnixHTTP(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, path: Path, platform: Platform, tokens: dict[str, str]) -> None:
        self.platform = platform
        self.tokens = tokens
        super().__init__(str(path), Handler)


class Handler(BaseHTTPRequestHandler):
    def address_string(self) -> str:
        return "local"

    def log_message(self, format, *args) -> None:
        LOG.debug(format, *args)

    def do_POST(self) -> None:
        self.connection.settimeout(30)
        try:
            credential = self.headers.get("Authorization", "").removeprefix("Bearer ")
            principal = next((name for name, token in self.server.tokens.items()
                              if hmac.compare_digest(token.encode(), credential.encode())), None)
            if principal is None:
                raise PlatformError("UNAUTHORIZED", "A local capability token is required", 401)
            if not self.path.startswith("/v1/tools/"):
                raise PlatformError("NOT_FOUND", "Unknown endpoint", 404)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > MAX_REQUEST:
                    raise ValueError("invalid length")
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError("expected object")
                encode(body)
            except (ValueError, UnicodeError) as exc:
                raise PlatformError("INVALID_REQUEST", "Expected a finite JSON object") from exc
            response = self.server.platform.call(self.path.removeprefix("/v1/tools/"), body, principal)
            self._respond(200, response)
        except PlatformError as exc:
            self._respond(exc.status, exc.response())
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            LOG.exception("Local tool request failed")
            self._respond(500, PlatformError("INTERNAL_ERROR", "Local tool request failed", 500).response())

    def _respond(self, code: int, body: dict) -> None:
        content = encode(body)
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


def serve(state: Path, config_path: Path) -> None:
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    os.umask(0o077)
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = state / "platform.sock"
    with (state / "writer.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("State already has a running writer") from exc
        path.unlink(missing_ok=True)
        tokens = {"operator": secrets.token_urlsafe(32)}
        if config.get("worker_profiles"):
            tokens["worker"] = secrets.token_urlsafe(32)
        for name, token in tokens.items():
            token_path = state / f"{name}.token"
            token_path.write_text(token + "\n", encoding="utf-8")
            token_path.chmod(0o600)
        platform = Platform(state, config)
        try:
            with UnixHTTP(path, platform, tokens) as server:
                server.serve_forever(poll_interval=0.2)
        finally:
            path.unlink(missing_ok=True)
            platform.close()
