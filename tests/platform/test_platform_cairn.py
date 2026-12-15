"""Opt-in WSL integration against the pinned, unmodified Cairn server and scheduler."""

from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

import pytest
import yaml

from factorlab.platform.common import ROOT
from test_platform import RunningServer, fixture_config

CAIRN = ROOT / ".venv/cairn-platform/bin/cairn"
CAIRN_PYTHON = CAIRN.with_name("python")
CAIRN_REV = "8e7e0ea67552383851dfcabfba0c4e9c8d007878"
CAIRN_SOURCE = ROOT / "artifacts/cache/platform/cairn"

pytestmark = pytest.mark.skipif(
    os.environ.get("FACTOR_PLATFORM_CAIRN") != "1", reason="Opt-in pinned Cairn/bubblewrap integration",
)


@contextmanager
def running(command, log):
    with log.open("wb") as output:
        process = subprocess.Popen(command, stdout=output, stderr=output)
    try:
        yield process
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=15)


def wait_for(check, log, timeout=35):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if result := check():
                return result
        except (ConnectionError, urllib.error.URLError):
            pass
        time.sleep(0.2)
    pytest.fail(f"Condition timed out. {log.read_text()[-8000:]}")


def dispatch_config(directory, url, name, task, env=None):
    config = {
        "server": url, "runtime": {"execution": "local", "worker_healthcheck": "disabled",
                                   "interval": 1, "prompt_group": "mock", "max_workers": 1,
                                   "healthcheck_timeout": 5,
                                   "max_running_projects": 1, "max_project_workers": 1},
        "tasks": {"bootstrap": {"timeout": 10, "conclude_timeout": 4},
                  "reason": {"timeout": 10}, "explore": {"timeout": 60, "conclude_timeout": 4}},
        "local": {"workspace_root": str(directory / name)},
        "workers": [{"name": name, "type": "mock", "task_types": [task],
                     "max_running": 1, "priority": 0, "env": env or {}}],
    }
    path = directory / f"{name}.yaml"
    path.write_text(yaml.safe_dump(config))
    return path


def test_pinned_cairn_quantitative_seam(tmp_path):
    assert subprocess.check_output(["git", "-C", CAIRN_SOURCE, "rev-parse", "HEAD"],
                                   text=True).strip() == CAIRN_REV
    bwrap = Path(os.environ["FACTOR_PLATFORM_BWRAP"]).expanduser().resolve()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    server_log = tmp_path / "cairn.log"
    bootstrap_log = tmp_path / "bootstrap.log"
    reason_log = tmp_path / "reason.log"
    quant_log = tmp_path / "quant.log"
    sentinel = tmp_path / "private" / "terminal-holdout"
    sentinel.parent.mkdir()
    sentinel.write_text("synthetic terminal reference")
    trial = RunningServer(fixture_config(tmp_path), tmp_path / "state")
    evidence = {"cairn_revision": CAIRN_REV, "runtime": "WSL Ubuntu / local / synthetic"}

    def request(verb, path, body=None, expected=200):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url + path, data=data, method=verb,
                                     headers={"Content-Type": "application/json"})
        try:
            result = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as error:
            if error.code == expected:
                return json.loads(error.read())
            pytest.fail(f"{verb} {path}: {error.code} {error.read()}")
        with result:
            assert result.status in {expected, 201}
            return json.load(result)

    def create(title, bootstrap):
        detail = request("POST", "/projects", {
            "title": title, "origin": "Synthetic long-only signal panel",
            "goal": "Record deterministic factor evaluation evidence", "bootstrap_enabled": bootstrap,
        })
        return detail.get("project", detail)["id"]

    def detail(project):
        return request("GET", f"/projects/{project}")

    def completed(project):
        graph = detail(project)
        return graph if graph["project"]["status"] == "completed" else None

    try:
        with running([CAIRN, "serve", "--port", str(port), "--db-path", tmp_path / "cairn.sqlite3"],
                     server_log):
            wait_for(lambda: request("GET", "/settings"), server_log)
            request("PUT", "/settings", {"intent_timeout": 5, "reason_timeout": 5})
            boot_project = create("Synthetic bootstrap", True)
            config = dispatch_config(tmp_path, url, "bootstrap-probe", "bootstrap")
            with running([CAIRN, "dispatch", "--config", config], bootstrap_log):
                boot_graph = wait_for(lambda: completed(boot_project), bootstrap_log)
            assert any("mock fact for bootstrap" == fact["description"] for fact in boot_graph["facts"])
            evidence["bootstrap_complete"] = boot_project

            reopened = request("POST", f"/projects/{boot_project}/reopen",
                               {"description": "Require a quantitative evidence check",
                                "creator": "platform-probe"})
            assert reopened["project"]["status"] == "active"
            assert reopened["fact"]["description"] == "Require a quantitative evidence check"
            evidence["reopen"] = reopened["fact"]["id"]
            outcomes = json.dumps({"delay": [0, 0], "outcomes": {"complete": 1, "intent": 0}})
            config = dispatch_config(tmp_path, url, "reason-probe", "reason", {"MOCK_REASON": outcomes})
            with running([CAIRN, "dispatch", "--config", config], reason_log):
                reason_graph = wait_for(lambda: completed(boot_project), reason_log)
            assert any(edge["to"] == "goal" and edge["worker"] == "reason-probe"
                       for edge in reason_graph["intents"])
            evidence["reason_complete"] = boot_project

            project = create("Synthetic quant evaluation", False)
            project_path = f"/projects/{project}"
            intent = request("POST", f"{project_path}/intents", {
                "from": ["origin"], "description": "Evaluate synthetic signal",
                "creator": "expired-worker", "worker": "expired-worker",
            })
            heartbeat = f"{project_path}/intents/{intent['id']}/heartbeat"
            request("POST", heartbeat, {"worker": "other-worker"}, expected=409)
            wait_for(lambda: next((item for item in detail(project)["intents"]
                                   if item["id"] == intent["id"] and item["worker"] is None), None),
                     server_log, timeout=12)
            config = dispatch_config(tmp_path, url, "quant-probe", "explore")
            command = [CAIRN_PYTHON, ROOT / "scripts/platform-cairn-dispatch.py",
                       bwrap, trial.state, sentinel, "development", "dispatch", "--config", config]

            def projection():
                for fact in detail(project)["facts"]:
                    if match := re.search(r"result_id=([0-9a-f-]+)", fact["description"]):
                        return fact["id"], match[1]
                return None

            with running(command, quant_log):
                fact_id, result_id = wait_for(projection, quant_log, timeout=65)
            graph = detail(project)
            assert any(item["id"] == intent["id"] and item["worker"] == "quant-probe"
                       and item["to"] == fact_id for item in graph["intents"])
            with sqlite3.connect(trial.state / "platform.sqlite3") as db:
                assert db.execute("SELECT id FROM result").fetchone() == (result_id,)
                assert db.execute("SELECT principal,allowed FROM access_event").fetchone() == ("worker", 0)
            evidence.update(lease_expired_and_reclaimed=intent["id"], result_id=result_id,
                            cairn_fact_id=fact_id, holdout_filesystem_and_tool_denied=True)
    finally:
        trial.close()

    if destination := os.environ.get("FACTOR_PLATFORM_CAIRN_REPORT"):
        report = Path(destination)
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps(evidence, indent=2) + "\n")
        for log in (server_log, bootstrap_log, reason_log, quant_log):
            (report.parent / f"cairn-{log.name}").write_bytes(log.read_bytes())
