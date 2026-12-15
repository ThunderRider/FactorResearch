"""SQLite state transitions for experiment registration, attempts and evidence."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from .common import PlatformError, digest, encode, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS project (
    id TEXT PRIMARY KEY, limit_attempts INTEGER NOT NULL CHECK(limit_attempts > 0)
);
CREATE TABLE IF NOT EXISTS experiment (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES project(id),
    fingerprint TEXT NOT NULL, candidate_version_id TEXT NOT NULL, spec TEXT NOT NULL,
    registered_at TEXT NOT NULL, UNIQUE(project_id, fingerprint)
);
CREATE TABLE IF NOT EXISTS attempt (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
    experiment_id TEXT NOT NULL REFERENCES experiment(id),
    purpose TEXT NOT NULL CHECK(purpose IN ('research', 'reproducibility')),
    state TEXT NOT NULL CHECK(state IN ('queued','running','succeeded','failed','timed_out','lost')),
    started_at TEXT, finished_at TEXT, error_code TEXT, message TEXT
);
CREATE TABLE IF NOT EXISTS request_key (
    project_id TEXT NOT NULL REFERENCES project(id), operation TEXT NOT NULL,
    key TEXT NOT NULL, request_hash TEXT NOT NULL, attempt_id TEXT NOT NULL REFERENCES attempt(id),
    PRIMARY KEY(project_id, operation, key)
);
CREATE TABLE IF NOT EXISTS budget_entry (
    attempt_id TEXT NOT NULL REFERENCES attempt(id), operation TEXT NOT NULL
        CHECK(operation IN ('reserve','settle')), quantity INTEGER NOT NULL CHECK(quantity = 1),
    created_at TEXT NOT NULL, PRIMARY KEY(attempt_id, operation)
);
CREATE TABLE IF NOT EXISTS result (
    id TEXT PRIMARY KEY, attempt_id TEXT NOT NULL UNIQUE REFERENCES attempt(id),
    manifest_sha256 TEXT NOT NULL, metrics TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS artifact (
    id TEXT PRIMARY KEY, result_id TEXT NOT NULL REFERENCES result(id),
    relative_path TEXT NOT NULL, sha256 TEXT NOT NULL, UNIQUE(result_id, relative_path)
);
CREATE TABLE IF NOT EXISTS outbox (
    event_id TEXT PRIMARY KEY, result_id TEXT NOT NULL UNIQUE REFERENCES result(id),
    event_type TEXT NOT NULL, payload TEXT NOT NULL, sync_status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS access_event (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, operation TEXT NOT NULL,
    principal TEXT NOT NULL, reference TEXT NOT NULL, allowed INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
PRAGMA user_version = 1;
"""


def _json(value: dict) -> str:
    return encode(value).decode()


class Store:
    def __init__(self, path: Path, project_id: str, limit: int) -> None:
        self.path, self.project_id = path, project_id
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            if db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
                raise RuntimeError("Unsupported SQLite schema version")
            db.executescript(SCHEMA)
            project = db.execute("SELECT * FROM project").fetchone()
            if project and (project["id"] != project_id or project["limit_attempts"] != limit):
                raise ValueError("State directory already has a different project or budget")
            db.execute("INSERT OR IGNORE INTO project VALUES (?, ?)", (project_id, limit))

    @contextmanager
    def connect(self, *, write: bool = False):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except BaseException:
            if write:
                db.rollback()
            raise
        finally:
            db.close()

    def _existing(self, db, operation: str, key: str, request_hash: str) -> str | None:
        row = db.execute(
            "SELECT * FROM request_key WHERE project_id=? AND operation=? AND key=?",
            (self.project_id, operation, key),
        ).fetchone()
        if row and row["request_hash"] != request_hash:
            raise PlatformError("IDEMPOTENCY_CONFLICT", "Key already used for a different request", 409)
        return row["attempt_id"] if row else None

    def existing(self, operation: str, key: str, request_hash: str) -> str | None:
        with self.connect() as db:
            return self._existing(db, operation, key, request_hash)

    def submit(self, operation: str, key: str, request_hash: str,
               spec: dict, replay_experiment: str | None = None) -> tuple[str, bool]:
        with self.connect(write=True) as db:
            existing = self._existing(db, operation, key, request_hash)
            if existing:
                return existing, True
            experiment = db.execute(
                "SELECT id FROM experiment WHERE project_id=? AND fingerprint=?",
                (self.project_id, spec["fingerprint"]),
            ).fetchone()
            if replay_experiment and (experiment is None or experiment["id"] != replay_experiment):
                raise PlatformError("NOT_FOUND", "Experiment not found", 404)
            if experiment and not replay_experiment:
                attempt = db.execute(
                    "SELECT id FROM attempt WHERE experiment_id=? ORDER BY seq LIMIT 1",
                    (experiment["id"],),
                ).fetchone()["id"]
                reused = True
            else:
                budget = self._budget(db)
                if budget["reserved"] + budget["settled"] >= budget["limit"]:
                    raise PlatformError("BUDGET_EXHAUSTED", "Evaluation attempt limit reached", 409)
                candidate_ref = digest({"candidate": spec["candidate"], "kind": spec["kind"],
                                        "scenario": spec["profile"]["scenario_version_id"]})
                experiment_id = experiment["id"] if experiment else str(uuid4())
                if not experiment:
                    db.execute("INSERT INTO experiment VALUES (?, ?, ?, ?, ?, ?)",
                               (experiment_id, self.project_id, spec["fingerprint"],
                                candidate_ref, _json(spec), now()))
                attempt = str(uuid4())
                purpose = "reproducibility" if replay_experiment else "research"
                db.execute(
                    "INSERT INTO attempt(id, experiment_id, purpose, state) VALUES (?,?,?,'queued')",
                    (attempt, experiment_id, purpose),
                )
                db.execute("INSERT INTO budget_entry VALUES (?, 'reserve', 1, ?)", (attempt, now()))
                reused = False
            db.execute("INSERT INTO request_key VALUES (?, ?, ?, ?, ?)",
                       (self.project_id, operation, key, request_hash, attempt))
            return attempt, reused

    def _budget(self, db) -> dict:
        operations = dict(db.execute(
            "SELECT operation, SUM(quantity) FROM budget_entry GROUP BY operation"
        ).fetchall())
        settled = operations.get("settle", 0)
        limit = db.execute("SELECT limit_attempts FROM project WHERE id=?",
                           (self.project_id,)).fetchone()[0]
        return {"unit": "evaluation_attempt", "limit": limit,
                "reserved": operations.get("reserve", 0) - settled, "settled": settled}

    def budget(self) -> dict:
        with self.connect() as db:
            return self._budget(db)

    def pending(self, state: str) -> list[str]:
        with self.connect() as db:
            return [row[0] for row in db.execute(
                "SELECT id FROM attempt WHERE state=? ORDER BY seq", (state,)
            )]

    def claim(self, attempt_id: str) -> bool:
        with self.connect(write=True) as db:
            return db.execute(
                "UPDATE attempt SET state='running',started_at=? WHERE id=? AND state='queued'",
                (now(), attempt_id),
            ).rowcount == 1

    def job(self, attempt_id: str) -> dict:
        with self.connect() as db:
            row = db.execute(
                """
                SELECT a.*, e.spec, e.fingerprint, e.candidate_version_id,
                       r.id AS result_id, r.metrics
                FROM attempt a JOIN experiment e ON e.id=a.experiment_id
                LEFT JOIN result r ON r.attempt_id=a.id WHERE a.id=?
                """, (attempt_id,),
            ).fetchone()
        if row is None:
            raise PlatformError("NOT_FOUND", "Job not found", 404)
        return dict(row)

    def experiment(self, experiment_id: str) -> str:
        with self.connect() as db:
            row = db.execute("SELECT spec FROM experiment WHERE id=? AND project_id=?",
                             (experiment_id, self.project_id)).fetchone()
        if row is None:
            raise PlatformError("NOT_FOUND", "Experiment not found", 404)
        return row["spec"]

    def finish(self, job: dict, result: dict | None = None, *,
               state: str = "succeeded", error: tuple[str, str] | None = None) -> None:
        attempt_id = job["id"]
        with self.connect(write=True) as db:
            updated = db.execute(
                """
                UPDATE attempt SET state=?,finished_at=?,error_code=?,message=?
                WHERE id=? AND state='running'
                """, (state, now(), *(error or (None, None)), attempt_id),
            )
            if not updated.rowcount:
                return
            db.execute("INSERT INTO budget_entry VALUES (?, 'settle', 1, ?)", (attempt_id, now()))
            if result is None:
                return
            result_id = result["result_id"]
            db.execute("INSERT INTO result VALUES (?, ?, ?, ?, ?)",
                       (result_id, attempt_id, result["manifest_sha256"],
                        _json(result["metrics"]), now()))
            for artifact in result["artifacts"]:
                db.execute("INSERT INTO artifact VALUES (?, ?, ?, ?)",
                           (artifact["artifact_id"], result_id, artifact["path"], artifact["sha256"]))
            event_id = str(uuid4())
            event = {"event_id": event_id, "result_id": result_id, "attempt_id": attempt_id,
                     "experiment_id": job["experiment_id"],
                     "manifest_sha256": result["manifest_sha256"]}
            db.execute("INSERT INTO outbox VALUES (?, ?, 'result.accepted', ?, 'pending', ?)",
                       (event_id, result_id, _json(event), now()))

    def artifacts(self, result_id: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM artifact WHERE result_id=? ORDER BY relative_path", (result_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def artifact(self, artifact_id: str) -> dict:
        with self.connect() as db:
            row = db.execute(
                """
                SELECT f.*, r.attempt_id, a.experiment_id, e.spec
                FROM artifact f JOIN result r ON r.id=f.result_id
                JOIN attempt a ON a.id=r.attempt_id JOIN experiment e ON e.id=a.experiment_id
                WHERE f.id=?
                """, (artifact_id,),
            ).fetchone()
        if row is None:
            raise PlatformError("NOT_FOUND", "Evidence not found", 404)
        return dict(row)

    def record_access(self, operation: str, principal: str, reference: str, allowed: bool) -> None:
        with self.connect(write=True) as db:
            db.execute("INSERT INTO access_event(operation,principal,reference,allowed,created_at)"
                       " VALUES (?,?,?,?,?)", (operation, principal, reference, allowed, now()))
