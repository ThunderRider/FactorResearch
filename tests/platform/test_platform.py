"""Local platform contract tests, with synthetic market observations only."""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import pytest
import yaml

from factorlab.platform.client import call
from factorlab.platform.common import ROOT, PlatformError, file_hash

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="WSL/Linux service")
REQUEST = {"profile_id": "development", "candidate": {"factors": ["signal"]}}


def fixture_config(directory: Path, **overrides) -> Path:
    prices = directory / "signal.parquet"
    rows = []
    for day, date in enumerate(pd.bdate_range("2025-01-06", periods=8)):
        for ticker in range(10):
            rows.append({"date": date, "pool": "mac", "ticker": str(ticker), "tradable": True,
                         "signal": float(ticker), "liquidity": float(ticker % 3),
                         "label": (ticker + day - 8) / 1000})
    pd.DataFrame(rows).to_parquet(prices, index=False)
    profile = {
        "kind": "development", "visibility": "development", "scenario_version_id": "scenario-v1",
        "sample_plan_id": "dev-sample-v1", "policy_version_id": "policy-v1", "panel": str(prices),
        "panel_sha256": file_hash(prices), "label": "label", "allowed_factors": ["signal"],
        "pools": ["mac"], "min_names": 4, "nw_lag": 2, "n_quantiles": 2,
        "orth_controls": ["liquidity"], "n_picks": 2, "max_exposure": 1.0, "max_weight": 0.6,
        "cost_one_way": 0.001, **overrides,
    }
    config = {"project_id": "test-platform", "evaluation_attempt_limit": 3,
              "worker_profiles": ["development"], "profiles": {"development": profile}}
    path = directory / "config.yaml"
    path.write_text(yaml.safe_dump(config))
    return path


class RunningServer:
    def __init__(self, config: Path, state: Path, patch: str = ""):
        self.state = state
        self.log = state.parent / "service.log"
        previous = (state / "operator.token").read_bytes() if (state / "operator.token").exists() else None
        args = ["--state", str(state), "serve", "--config", str(config)]
        command = [sys.executable, "-m", "factorlab.platform", *args]
        if patch:
            command = [sys.executable, "-c",
                       patch + "\nfrom factorlab.platform.__main__ import main\nraise SystemExit(main())",
                       *args]
        with self.log.open("ab") as output:
            self.process = subprocess.Popen(command, cwd=ROOT, stdout=output, stderr=output,
                                            env={**os.environ, "PYTHONPATH": str(ROOT / "src")})
        try:
            for _ in range(100):
                assert self.process.poll() is None, self.log.read_text()
                try:
                    if ((state / "operator.token").read_bytes() != previous
                            and self.api("budget", {})["limit"]):
                        break
                except OSError:
                    pass
                time.sleep(0.05)
            else:
                pytest.fail(self.log.read_text())
        except BaseException:
            self.close()
            raise

    def api(self, operation, payload, role="operator"):
        token = (self.state / f"{role}.token").read_text().strip()
        return call(self.state / "platform.sock", token, operation, payload)

    def done(self, job):
        deadline = time.monotonic() + 20
        while job["attempt_status"] in ("queued", "running") and time.monotonic() < deadline:
            time.sleep(0.1)
            job = self.api("get_job", {"job_id": job["job_id"]})
        assert job["attempt_status"] not in ("queued", "running"), self.log.read_text()
        return job

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=15)


@pytest.fixture
def server(tmp_path):
    instance = RunningServer(fixture_config(tmp_path), tmp_path / "state")
    yield instance
    instance.close()


def test_concurrent_submit_replay_and_evidence(server):
    def submit(key):
        return server.api("evaluate_factor", {**REQUEST, "idempotency_key": key})

    with ThreadPoolExecutor(2) as pool:
        left, right = tuple(pool.map(submit, ("left", "right")))
    assert left["job_id"] == right["job_id"]
    first = server.done(left)
    assert first["attempt_status"] == "succeeded", first
    assert first["result"]["factor_diagnostics"][0]["n_days"] == 8
    assert server.api("budget", {})["settled"] == 1
    artifact = next(item for item in first["artifacts"] if item["relative_path"] == "manifest.json")
    evidence = server.api("get_evidence", {"artifact_id": artifact["id"]}, role="worker")
    manifest = json.loads(base64.b64decode(evidence["content_base64"]))
    assert manifest["fingerprint"] == first["fingerprint"]
    with pytest.raises(PlatformError, match="already used"):
        server.api("evaluate_factor", {**REQUEST, "idempotency_key": "left", "candidate": {}})
    replay = server.api("replay", {"experiment_id": first["experiment_id"], "idempotency_key": "replay"})
    assert replay["purpose"] == "reproducibility" and replay["job_id"] != first["job_id"]
    assert server.done(replay)["attempt_status"] == "succeeded"
    with sqlite3.connect(server.state / "platform.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM experiment").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM outbox").fetchone() == (2,)


def test_strategy_scope_and_budget(server):
    with pytest.raises(PlatformError) as denied:
        server.api("evaluate_factor", {**REQUEST, "idempotency_key": "denied",
                   "sample_segment_ref": "terminal-holdout"}, role="worker")
    assert denied.value.code == "VISIBILITY_DENIED"
    job = server.done(server.api("evaluate_strategy", {**REQUEST, "idempotency_key": "strategy"}))
    assert job["attempt_status"] == "succeeded", job
    assert job["result"]["gates"]["7"]["status"] == "not_evaluated"
    assert job["result"]["metrics"]["mean_turnover_one_way"]["value"] == pytest.approx(0.9375)
    with sqlite3.connect(server.state / "platform.sqlite3") as db:
        assert db.execute("SELECT principal,allowed FROM access_event").fetchone() == ("worker", 0)
    for index in range(2):
        server.done(server.api("replay", {"experiment_id": job["experiment_id"],
                                         "idempotency_key": f"replay-{index}"}))
    with pytest.raises(PlatformError) as exhausted:
        server.api("replay", {"experiment_id": job["experiment_id"], "idempotency_key": "fourth"})
    assert exhausted.value.code == "BUDGET_EXHAUSTED"


@pytest.mark.parametrize("tamper", [False, True])
def test_recovery_between_publish_and_commit(tmp_path, tamper):
    patch = """
import os
from factorlab.platform.store import Store
original = Store.finish
def crash(self, job, result=None, **kwargs):
    if result is not None:
        os._exit(77)
    return original(self, job, result, **kwargs)
Store.finish = crash
"""
    config = fixture_config(tmp_path)
    state = tmp_path / "state"
    instance = RunningServer(config, state, patch)
    try:
        job = instance.api("evaluate_strategy", {**REQUEST, "idempotency_key": "crash"})
        assert instance.process.wait(timeout=20) == 77, instance.log.read_text()
    finally:
        instance.close()

    if tamper:
        artifact = next((state / "evidence").glob("*/*/metrics.json"))
        artifact.write_text("{}")
    for _ in range(2):
        instance = RunningServer(config, state)
        try:
            recovered = instance.api("get_job", {"job_id": job["job_id"]})
            assert recovered["attempt_status"] == ("lost" if tamper else "succeeded")
            assert bool(recovered["result_id"]) is (not tamper)
            budget = instance.api("budget", {})
            assert (budget["reserved"], budget["settled"]) == (0, 1)
        finally:
            instance.close()
    assert bool(list((state / "quarantine").iterdir())) is tamper


def test_panel_preflight_failure_and_timeout(tmp_path):
    config = fixture_config(tmp_path, timeout_seconds=0.01)
    instance = RunningServer(config, tmp_path / "state")
    try:
        response = instance.api("preflight", {"profile_id": "development"})
        assert response["status"] == "ready"
        job = instance.done(instance.api("evaluate_factor", {**REQUEST, "idempotency_key": "timeout"}))
        assert job["attempt_status"] == "timed_out"
        assert job["error"]["code"] == "EXECUTION_TIMEOUT"
        (tmp_path / "signal.parquet").unlink()
        response = instance.api("preflight", {"profile_id": "development"})
        assert response["status"] == "blocked"
        assert response["blockers"][0]["code"] == "DATA_UNAVAILABLE"
    finally:
        instance.close()
