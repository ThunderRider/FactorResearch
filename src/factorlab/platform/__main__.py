"""CLI for the WSL research evaluation service."""

from __future__ import annotations

import argparse
import base64
import json
import logging
import signal
from pathlib import Path
from uuid import uuid4

from .client import call
from .common import DEFAULT_CONFIG, DEFAULT_STATE, PlatformError

TOOLS = ("preflight", "evaluate_factor", "evaluate_strategy", "get_job", "get_evidence",
         "replay", "budget")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--token-file", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    server = commands.add_parser("serve")
    server.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    preflight = commands.add_parser("preflight")
    preflight.add_argument("profile_id")
    for operation in ("evaluate_factor", "evaluate_strategy"):
        evaluate = commands.add_parser(operation)
        evaluate.add_argument("profile_id")
        evaluate.add_argument("--factors", nargs="+")
        evaluate.add_argument("--key")
    job = commands.add_parser("get_job")
    job.add_argument("job_id")
    evidence = commands.add_parser("get_evidence")
    evidence.add_argument("artifact_id")
    evidence.add_argument("--out", type=Path)
    replay = commands.add_parser("replay")
    replay.add_argument("experiment_id")
    replay.add_argument("--key")
    commands.add_parser("budget")
    raw = commands.add_parser("call")
    raw.add_argument("operation", choices=TOOLS)
    raw.add_argument("json")
    args = parser.parse_args()
    state = args.state.resolve()
    try:
        if args.command == "serve":
            from .service import serve
            logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

            def stop(*_unused):
                raise KeyboardInterrupt
            signal.signal(signal.SIGTERM, stop)
            serve(state, args.config)
            return 0
        token = (args.token_file or (state / "operator.token")).read_text().strip()
        operation = args.command
        payload = {}
        if operation in ("preflight", "evaluate_factor", "evaluate_strategy"):
            payload["profile_id"] = args.profile_id
        if operation in ("evaluate_factor", "evaluate_strategy", "replay"):
            payload["idempotency_key"] = args.key or str(uuid4())
        if operation in ("evaluate_factor", "evaluate_strategy") and args.factors:
            payload["candidate"] = {"factors": args.factors}
        elif operation == "replay":
            payload["experiment_id"] = args.experiment_id
        elif operation == "get_job":
            payload["job_id"] = args.job_id
        elif operation == "get_evidence":
            payload["artifact_id"] = args.artifact_id
        elif operation == "call":
            operation, payload = args.operation, json.loads(args.json)
        result = call(state / "platform.sock", token, operation, payload)
        if operation == "get_evidence" and getattr(args, "out", None):
            args.out.write_bytes(base64.b64decode(result.pop("content_base64")))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except KeyboardInterrupt:
        return 0
    except PlatformError as exc:
        print(json.dumps(exc.response(), ensure_ascii=False))
    except (OSError, ValueError, RuntimeError) as exc:
        print(json.dumps({"code": "LOCAL_ERROR", "message": str(exc)}, ensure_ascii=False))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
