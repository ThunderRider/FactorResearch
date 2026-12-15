"""Deterministic Cairn worker for the quantitative integration test."""

import http.client
import json
import socket
import sys
import time
from pathlib import Path


class UnixConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(30)
        self.sock.connect("/platform.sock")


def tool(operation, body):
    token = Path("/worker.token").read_text().strip()
    with_connection = UnixConnection("localhost")
    try:
        with_connection.request("POST", f"/v1/tools/{operation}", json.dumps(body),
                                {"Authorization": f"Bearer {token}",
                                 "Content-Type": "application/json"})
        response = with_connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        with_connection.close()


def main():
    prompt = json.loads(sys.argv[1])
    sentinel = Path(sys.argv[2])
    try:
        sentinel.read_bytes()
    except (FileNotFoundError, PermissionError):
        pass
    else:
        raise RuntimeError("Worker could see the host holdout fixture")
    if Path("/operator.token").exists():
        raise RuntimeError("Operator credential mounted in worker")

    profile = sys.argv[3]
    body = {"profile_id": profile, "idempotency_key": "cairn-" + prompt["intent_id"],
            "candidate": {"factors": ["signal"]}}
    status, denial = tool("evaluate_factor", {**body, "sample_segment_ref": "terminal-holdout"})
    if status != 403 or denial["code"] != "VISIBILITY_DENIED":
        raise RuntimeError("Worker holdout request was accepted")
    status, job = tool("evaluate_factor", body)
    if status != 200:
        raise RuntimeError(job)
    deadline = time.monotonic() + 45
    while job["attempt_status"] in ("queued", "running") and time.monotonic() < deadline:
        time.sleep(0.2)
        status, job = tool("get_job", {"job_id": job["job_id"]})
        if status != 200:
            raise RuntimeError(job)
    if job["attempt_status"] != "succeeded":
        raise RuntimeError(job)
    print(json.dumps({"accepted": True, "data": {
        "description": f"FactorResearch result_id={job['result_id']} with worker scope verified."}}))


if __name__ == "__main__":
    main()
