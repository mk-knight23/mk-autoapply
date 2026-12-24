"""SQLite-backed durable task queue for multi-candidate orchestration (WAL mode).

Design goals:
- Atomic claims via ``BEGIN IMMEDIATE`` + lease expiry (safe across separate worker processes).
- Fencing: a worker can only renew/complete a task while it holds the active lease.
- Submission safety: once a SUBMIT_APPLICATION task reaches SUBMISSION_INTENT and its
  worker lease expires, the task is moved to SUBMISSION_UNKNOWN (never blindly retried).
- Idempotency keys prevent duplicate enqueue for the same candidate + job + task type.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Iterable

TASK_TYPES = (
    "DISCOVER_JOBS",
    "NORMALIZE_JOB",
    "MATCH_CANDIDATE",
    "PREPARE_APPLICATION",
    "VALIDATE_PROFILE",
    "OPEN_APPLICATION",
    "FILL_APPLICATION",
    "REVIEW_APPLICATION",
    "SUBMIT_APPLICATION",
    "VERIFY_SUBMISSION",
    "RECONCILE_UNKNOWN",
    "CLOSE_BROWSER",
    "CLEANUP_ARTIFACTS",
)
STATUSES = (
    "PENDING",
    "CLAIMED",
    "RUNNING",
    "BLOCKED",
    "PAUSED",
    "RETRY_WAIT",
    "REVIEW_REQUIRED",
    "SUBMISSION_INTENT",
    "SUBMISSION_UNKNOWN",
    "CONFIRMED",
    "FAILED",
    "CANCELLED",
    "EXPIRED",
)
TERMINAL_STATUSES = {"CONFIRMED", "FAILED", "CANCELLED", "EXPIRED", "SUBMISSION_UNKNOWN", "REVIEW_REQUIRED"}
RETRYABLE_FROM = {"PENDING", "RETRY_WAIT"}


_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    task_type TEXT NOT NULL,
    candidate_id TEXT NOT NULL DEFAULT '',
    job_id TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'PENDING',
    attempt INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    worker_id TEXT,
    lease_expires_at REAL,
    priority INTEGER NOT NULL DEFAULT 0,
    scheduled_at REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    error_category TEXT,
    retry_eligible INTEGER NOT NULL DEFAULT 1,
    idempotency_key TEXT UNIQUE,
    evidence_ref TEXT,
    payload_json TEXT NOT NULL DEFAULT '{}',
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_claim ON tasks(status, task_type, scheduled_at, priority);
CREATE INDEX IF NOT EXISTS idx_tasks_candidate ON tasks(candidate_id, status);
CREATE INDEX IF NOT EXISTS idx_tasks_lease ON tasks(status, lease_expires_at);
"""


class TaskQueue:
    """Durable SQLite task queue. Each instance opens short-lived connections (WAL)."""

    def __init__(self, db_path: str | Path, *, max_attempts_default: int = 3):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.max_attempts_default = int(max_attempts_default)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(_SCHEMA)
        finally:
            conn.close()

    # ------------------------------------------------------------------ enqueue
    def enqueue(
        self,
        task_type: str,
        *,
        candidate_id: str = "",
        job_id: str = "",
        platform: str = "",
        payload: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        priority: int = 0,
        max_attempts: int | None = None,
        scheduled_at: float | None = None,
    ) -> str:
        if task_type not in TASK_TYPES:
            raise ValueError(f"unknown task_type {task_type!r}")
        task_id = f"T-{uuid.uuid4().hex[:16]}"
        now = time.time()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                """INSERT OR IGNORE INTO tasks
                (task_id, task_type, candidate_id, job_id, platform, status, attempt, max_attempts,
                 priority, scheduled_at, created_at, updated_at, idempotency_key, payload_json)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    task_id, task_type, candidate_id, job_id, platform, "PENDING", 0,
                    int(max_attempts if max_attempts is not None else self.max_attempts_default),
                    int(priority), float(scheduled_at if scheduled_at is not None else now), now, now,
                    idempotency_key, json.dumps(payload or {}, sort_keys=True),
                ),
            )
            if cur.rowcount == 0 and idempotency_key:
                row = conn.execute("SELECT task_id FROM tasks WHERE idempotency_key=?", (idempotency_key,)).fetchone()
                conn.execute("COMMIT")
                return str(row["task_id"]) if row else task_id
            conn.execute("COMMIT")
            return task_id
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    # -------------------------------------------------------------------- claim
    def claim(
        self,
        worker_id: str,
        *,
        lease_seconds: float = 120.0,
        task_types: Iterable[str] | None = None,
        candidate_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Atomically claim one due task and assign a lease to this worker."""

        if not worker_id:
            raise ValueError("worker_id is required")
        now = time.time()
        types = [t for t in (task_types or []) if t]
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            where = ["status IN ('PENDING','RETRY_WAIT')", "scheduled_at <= ?"]
            params: list[Any] = [now]
            if types:
                where.append("task_type IN (" + ",".join("?" for _ in types) + ")")
                params.extend(types)
            if candidate_id:
                where.append("candidate_id = ?")
                params.append(candidate_id)
            row = conn.execute(
                f"SELECT * FROM tasks WHERE {' AND '.join(where)} ORDER BY priority DESC, scheduled_at ASC LIMIT 1",
                params,
            ).fetchone()
            if row is None:
                conn.execute("COMMIT")
                return None
            new_attempt = int(row["attempt"]) + 1
            conn.execute(
                """UPDATE tasks SET status='RUNNING', attempt=?, worker_id=?, started_at=COALESCE(started_at, ?),
                   lease_expires_at=?, updated_at=? WHERE task_id=? AND status IN ('PENDING','RETRY_WAIT')""",
                (new_attempt, worker_id, now, now + float(lease_seconds), now, row["task_id"]),
            )
            claimed = conn.execute("SELECT * FROM tasks WHERE task_id=?", (row["task_id"],)).fetchone()
            conn.execute("COMMIT")
            return dict(claimed) if claimed else None
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    # -------------------------------------------------------------- lease/fence
    def renew_lease(self, task_id: str, worker_id: str, *, lease_seconds: float = 120.0) -> bool:
        now = time.time()
        conn = self._connect()
        try:
            cur = conn.execute(
                "UPDATE tasks SET lease_expires_at=?, updated_at=? WHERE task_id=? AND worker_id=? AND status IN ('RUNNING','SUBMISSION_INTENT')",
                (now + float(lease_seconds), now, task_id, worker_id),
            )
            return cur.rowcount > 0
        finally:
            conn.close()

    def mark_submission_intent(self, task_id: str, worker_id: str, *, evidence_ref: str = "") -> bool:
        """Persist durable intent immediately before clicking the final submit control."""

        now = time.time()
        conn = self._connect()
        try:
            cur = conn.execute(
                "UPDATE tasks SET status='SUBMISSION_INTENT', evidence_ref=COALESCE(NULLIF(?, ''), evidence_ref), updated_at=? "
                "WHERE task_id=? AND worker_id=? AND status='RUNNING'",
                (evidence_ref, now, task_id, worker_id),
            )
            return cur.rowcount > 0
        finally:
            conn.close()

    def complete(
        self,
        task_id: str,
        worker_id: str,
        *,
        status: str = "CONFIRMED",
        evidence_ref: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> bool:
        if status not in TERMINAL_STATUSES:
            raise ValueError(f"completion status must be terminal, got {status!r}")
        now = time.time()
        payload_json = json.dumps(payload, sort_keys=True) if payload is not None else None
        conn = self._connect()
        try:
            cur = conn.execute(
                """UPDATE tasks SET status=?, finished_at=?, lease_expires_at=NULL, evidence_ref=COALESCE(?, evidence_ref),
                   payload_json=CASE WHEN ? IS NULL THEN payload_json ELSE ? END, updated_at=?
                   WHERE task_id=? AND worker_id=? AND status IN ('RUNNING','SUBMISSION_INTENT')""",
                (status, now, evidence_ref, payload_json, payload_json, now, task_id, worker_id),
            )
            return cur.rowcount > 0
        finally:
            conn.close()

    def fail(
        self,
        task_id: str,
        worker_id: str,
        *,
        error_category: str,
        retry_eligible: bool = True,
        backoff_seconds: float = 30.0,
        max_attempts: int | None = None,
    ) -> str | None:
        """Record a failure; schedule retry when eligible. Never retries submission intent."""

        now = time.time()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM tasks WHERE task_id=? AND worker_id=? AND status IN ('RUNNING','SUBMISSION_INTENT')",
                (task_id, worker_id),
            ).fetchone()
            if row is None:
                conn.execute("COMMIT")
                return None
            # A failed/uncertain submission after intent must go to reconciliation, never retry.
            if row["status"] == "SUBMISSION_INTENT" or row["task_type"] == "SUBMIT_APPLICATION":
                new_status = "SUBMISSION_UNKNOWN" if row["status"] == "SUBMISSION_INTENT" else (
                    "RETRY_WAIT" if retry_eligible and int(row["attempt"]) < int(max_attempts or row["max_attempts"]) else "FAILED"
                )
            else:
                limit = int(max_attempts if max_attempts is not None else row["max_attempts"])
                new_status = "RETRY_WAIT" if retry_eligible and int(row["attempt"]) < limit else "FAILED"
            schedule = now + max(0.0, float(backoff_seconds))
            conn.execute(
                """UPDATE tasks SET status=?, error_category=?, retry_eligible=?, scheduled_at=?, finished_at=?,
                   lease_expires_at=NULL, updated_at=? WHERE task_id=? AND worker_id=?""",
                (new_status, error_category, 1 if retry_eligible else 0, schedule,
                 now if new_status == "FAILED" else None, now, task_id, worker_id),
            )
            conn.execute("COMMIT")
            return new_status
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def reclaim_expired(self, *, now: float | None = None, backoff_seconds: float = 0.0) -> dict[str, int]:
        """Recover tasks whose worker lease expired.

        RUNNING tasks become RETRY_WAIT (if attempts remain) or FAILED.
        SUBMISSION_INTENT tasks become SUBMISSION_UNKNOWN and are never retried automatically.
        """

        now = now or time.time()
        result = {"requeued": 0, "failed": 0, "submission_unknown": 0}
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT * FROM tasks WHERE status IN ('RUNNING','SUBMISSION_INTENT') AND lease_expires_at IS NOT NULL AND lease_expires_at < ?",
                (now,),
            ).fetchall()
            for row in rows:
                if row["status"] == "SUBMISSION_INTENT":
                    conn.execute(
                        "UPDATE tasks SET status='SUBMISSION_UNKNOWN', finished_at=?, lease_expires_at=NULL, "
                        "error_category='LEASE_EXPIRED_DURING_SUBMISSION', retry_eligible=0, updated_at=? WHERE task_id=?",
                        (now, now, row["task_id"]),
                    )
                    result["submission_unknown"] += 1
                elif int(row["attempt"]) < int(row["max_attempts"]) and int(row["retry_eligible"]) == 1:
                    conn.execute(
                        "UPDATE tasks SET status='RETRY_WAIT', scheduled_at=?, lease_expires_at=NULL, worker_id=NULL, "
                        "error_category='LEASE_EXPIRED', updated_at=? WHERE task_id=?",
                        (now + max(0.0, backoff_seconds), now, row["task_id"]),
                    )
                    result["requeued"] += 1
                else:
                    conn.execute(
                        "UPDATE tasks SET status='FAILED', finished_at=?, lease_expires_at=NULL, "
                        "error_category='LEASE_EXPIRED', updated_at=? WHERE task_id=?",
                        (now, now, row["task_id"]),
                    )
                    result["failed"] += 1
            conn.execute("COMMIT")
            return result
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    # ---------------------------------------------------------------- reporting
    def get(self, task_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_tasks(self, *, status: str | None = None, candidate_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        where: list[str] = []
        params: list[Any] = []
        if status:
            where.append("status=?")
            params.append(status)
        if candidate_id:
            where.append("candidate_id=?")
            params.append(candidate_id)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        conn = self._connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM tasks{clause} ORDER BY created_at DESC LIMIT ?", [*params, int(limit)]
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def stats(self) -> dict[str, Any]:
        conn = self._connect()
        try:
            by_status = {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) n FROM tasks GROUP BY status")}
            by_type = {r["task_type"]: r["n"] for r in conn.execute("SELECT task_type, COUNT(*) n FROM tasks GROUP BY task_type")}
            total = conn.execute("SELECT COUNT(*) n FROM tasks").fetchone()["n"]
            return {"total": total, "by_status": by_status, "by_type": by_type}
        finally:
            conn.close()

    def cancel(self, task_id: str, *, reason: str = "cancelled") -> bool:
        conn = self._connect()
        try:
            cur = conn.execute(
                "UPDATE tasks SET status='CANCELLED', finished_at=?, error_category=?, lease_expires_at=NULL, updated_at=? "
                "WHERE task_id=? AND status NOT IN ('CONFIRMED','FAILED','CANCELLED','EXPIRED','SUBMISSION_UNKNOWN')",
                (time.time(), reason, time.time(), task_id),
            )
            return cur.rowcount > 0
        finally:
            conn.close()
