"""Candidate-scoped transactional application reservations (SQLite, WAL).

Prevents two workers from submitting the same application and records the durable
application lifecycle so a crash or restart can never resubmit a job whose
submission may already have reached the employer.

Design:

* one row per ``(candidate_id, job_key)`` — the primary key is the lock;
* claims carry a worker id and a lease that only expires while the row is still in
  a *pre-submission* state (``RESERVED``/``FORM_OPENED``/``FORM_COMPLETED``/``READY_TO_SUBMIT``);
  post-submission states are terminal for claiming purposes and can only move to
  another post-submission state (``VERIFIED_SUBMITTED``, ``UNKNOWN_PENDING_REVIEW``,
  ``FAILED_PERMANENT``);
* SQLite WAL + ``busy_timeout`` so concurrent worker processes serialize on the
  single ``INSERT`` / conditional ``UPDATE`` without a global lock file;
* the CSV ledger stays untouched — this is additive durable state, no migration of
  production data.

Enabled for the runner through ``MK_APPLICATION_RESERVATIONS=1`` so offline tests and
read-only tooling never create a database unless asked.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

# --------------------------------------------------------------------------- lifecycle

DISCOVERED = "DISCOVERED"
NORMALIZED = "NORMALIZED"
ELIGIBLE = "ELIGIBLE"
RESERVED = "RESERVED"
FORM_OPENED = "FORM_OPENED"
FORM_COMPLETED = "FORM_COMPLETED"
READY_TO_SUBMIT = "READY_TO_SUBMIT"
SUBMISSION_INITIATED = "SUBMISSION_INITIATED"
VERIFIED_SUBMITTED = "VERIFIED_SUBMITTED"
UNKNOWN_PENDING_REVIEW = "UNKNOWN_PENDING_REVIEW"
FAILED_RECOVERABLE = "FAILED_RECOVERABLE"
FAILED_PERMANENT = "FAILED_PERMANENT"
DUPLICATE = "DUPLICATE"
EXPIRED = "EXPIRED"

STATES: tuple[str, ...] = (
    DISCOVERED,
    NORMALIZED,
    ELIGIBLE,
    RESERVED,
    FORM_OPENED,
    FORM_COMPLETED,
    READY_TO_SUBMIT,
    SUBMISSION_INITIATED,
    VERIFIED_SUBMITTED,
    UNKNOWN_PENDING_REVIEW,
    FAILED_RECOVERABLE,
    FAILED_PERMANENT,
    DUPLICATE,
    EXPIRED,
)

#: States after which the employer may already have the application: never re-claim.
POST_SUBMIT_STATES: frozenset[str] = frozenset(
    {SUBMISSION_INITIATED, VERIFIED_SUBMITTED, UNKNOWN_PENDING_REVIEW}
)

#: States that hold a claim while the lease is valid.
ACTIVE_STATES: frozenset[str] = frozenset(
    {RESERVED, FORM_OPENED, FORM_COMPLETED, READY_TO_SUBMIT}
)

#: Terminal states that release the claim but still block a fresh claim.
BLOCKING_STATES: frozenset[str] = POST_SUBMIT_STATES | {VERIFIED_SUBMITTED, DUPLICATE, FAILED_PERMANENT}

#: Allowed forward transitions. Anything not listed is rejected.
_ALLOWED: dict[str, frozenset[str]] = {
    DISCOVERED: frozenset({NORMALIZED, ELIGIBLE, EXPIRED, DUPLICATE}),
    NORMALIZED: frozenset({ELIGIBLE, EXPIRED, DUPLICATE}),
    ELIGIBLE: frozenset({RESERVED, EXPIRED, DUPLICATE}),
    RESERVED: frozenset({FORM_OPENED, READY_TO_SUBMIT, SUBMISSION_INITIATED, VERIFIED_SUBMITTED, UNKNOWN_PENDING_REVIEW,
                         FAILED_RECOVERABLE, FAILED_PERMANENT, EXPIRED, DUPLICATE}),
    FORM_OPENED: frozenset({FORM_COMPLETED, READY_TO_SUBMIT, SUBMISSION_INITIATED, VERIFIED_SUBMITTED,
                            UNKNOWN_PENDING_REVIEW, FAILED_RECOVERABLE, FAILED_PERMANENT, EXPIRED, DUPLICATE}),
    FORM_COMPLETED: frozenset({READY_TO_SUBMIT, SUBMISSION_INITIATED, VERIFIED_SUBMITTED, UNKNOWN_PENDING_REVIEW,
                               FAILED_RECOVERABLE, FAILED_PERMANENT, EXPIRED, DUPLICATE}),
    READY_TO_SUBMIT: frozenset({SUBMISSION_INITIATED, VERIFIED_SUBMITTED, UNKNOWN_PENDING_REVIEW,
                                FAILED_RECOVERABLE, FAILED_PERMANENT, EXPIRED, DUPLICATE}),
    SUBMISSION_INITIATED: frozenset({VERIFIED_SUBMITTED, UNKNOWN_PENDING_REVIEW}),
    UNKNOWN_PENDING_REVIEW: frozenset({VERIFIED_SUBMITTED, FAILED_PERMANENT, FAILED_RECOVERABLE}),
    FAILED_RECOVERABLE: frozenset({RESERVED, FAILED_PERMANENT, EXPIRED, DUPLICATE}),
    VERIFIED_SUBMITTED: frozenset(),
    FAILED_PERMANENT: frozenset(),
    DUPLICATE: frozenset(),
    EXPIRED: frozenset(),
}

DEFAULT_LEASE_SEC = 1800


def transitions_from(state: str) -> frozenset[str]:
    """States reachable from ``state`` (empty for terminal/unknown states)."""
    return _ALLOWED.get((state or "").upper(), frozenset())


def transition_allowed(old: str, new: str) -> bool:
    old_u, new_u = (old or "").upper(), (new or "").upper()
    if old_u == new_u:
        return True
    if new_u not in STATES:
        return False
    return new_u in transitions_from(old_u)


def enabled() -> bool:
    """True when reservations are switched on for the runner (``MK_APPLICATION_RESERVATIONS``)."""
    return str(os.environ.get("MK_APPLICATION_RESERVATIONS") or "").strip().lower() in {"1", "true", "yes", "on"}


def store_path(root: str | Path | None = None) -> Path:
    """Resolve the reservations DB path (``MK_RESERVATIONS_DB`` or ``<root>/logs``)."""
    override = os.environ.get("MK_RESERVATIONS_DB")
    if override:
        return Path(override).expanduser()
    base = Path(root).expanduser() if root else Path(os.environ.get("MK_DATA_DIR") or ".")
    return base / "logs" / "application_reservations.sqlite3"


SCHEMA = """
CREATE TABLE IF NOT EXISTS application_reservations (
    candidate_id TEXT NOT NULL,
    job_key TEXT NOT NULL,
    platform TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    worker_id TEXT NOT NULL DEFAULT '',
    attempt_id TEXT NOT NULL DEFAULT '',
    lease_expires_at REAL NOT NULL DEFAULT 0,
    evidence TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (candidate_id, job_key)
);
CREATE INDEX IF NOT EXISTS idx_reservations_state ON application_reservations (state);
CREATE TABLE IF NOT EXISTS application_reservation_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id TEXT NOT NULL,
    job_key TEXT NOT NULL,
    state TEXT NOT NULL,
    at REAL NOT NULL,
    worker_id TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT ''
);
"""


class ReservationError(RuntimeError):
    """Raised for an illegal lifecycle transition."""


class ReservationStore:
    """SQLite-backed reservation store; safe to share across processes."""

    _init_lock = threading.Lock()
    _initialized_paths: set[str] = set()

    def __init__(self, path: str | Path, *, timeout: float = 5.0) -> None:
        self.path = Path(path)
        self.timeout = timeout
        self._ensure_initialized()

    def _ensure_initialized(self) -> None:
        key = str(self.path.resolve())
        with self._init_lock:
            if key in self._initialized_paths:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.path), timeout=self.timeout, isolation_level=None)
            try:
                conn.execute("PRAGMA busy_timeout=%d" % int(self.timeout * 1000))
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.executescript(SCHEMA)
            finally:
                conn.close()
            self._initialized_paths.add(key)

    # -- plumbing ---------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        self._ensure_initialized()
        conn = sqlite3.connect(str(self.path), timeout=self.timeout, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=%d" % int(self.timeout * 1000))
        return conn

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def _event(self, conn: sqlite3.Connection, candidate: str, job_key: str, state: str, worker: str, detail: str = "") -> None:
        conn.execute(
            "INSERT INTO application_reservation_events (candidate_id, job_key, state, at, worker_id, detail) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (candidate, job_key, state, time.time(), worker, detail[:500]),
        )

    # -- operations -------------------------------------------------------
    def get(self, candidate_id: str, job_key: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM application_reservations WHERE candidate_id = ? AND job_key = ?",
                (candidate_id, job_key),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def claim(
        self,
        candidate_id: str,
        job_key: str,
        *,
        platform: str = "",
        worker_id: str = "",
        lease_sec: int = DEFAULT_LEASE_SEC,
        state: str = RESERVED,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """Atomically claim ``(candidate_id, job_key)``.

        Returns ``(ok, reason, row)``.  ``ok`` is False with reason ``held`` when a live
        worker holds an unexpired lease, or ``already_submitted``/``terminal`` when the
        row is in a post-submit or terminal state.  An expired lease in a pre-submission
        state may be taken over (the previous worker died before submitting).
        """
        if state not in ACTIVE_STATES:
            raise ReservationError(f"claim state must be one of {sorted(ACTIVE_STATES)}")
        now = time.time()
        lease = now + max(1, int(lease_sec))
        attempt = uuid.uuid4().hex[:16]
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM application_reservations WHERE candidate_id = ? AND job_key = ?",
                (candidate_id, job_key),
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO application_reservations "
                    "(candidate_id, job_key, platform, state, worker_id, attempt_id, lease_expires_at, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (candidate_id, job_key, platform, state, worker_id, attempt, lease, now, now),
                )
                self._event(conn, candidate_id, job_key, state, worker_id, "claim")
                return True, "claimed", self._fetch(conn, candidate_id, job_key)
            current = str(row["state"] or "")
            if current in POST_SUBMIT_STATES:
                return False, "already_submitted", dict(row)
            if current in BLOCKING_STATES:
                return False, "terminal", dict(row)
            if current in ACTIVE_STATES and float(row["lease_expires_at"] or 0) > now:
                return False, "held", dict(row)
            conn.execute(
                "UPDATE application_reservations SET state = ?, platform = COALESCE(NULLIF(?, ''), platform), "
                "worker_id = ?, attempt_id = ?, lease_expires_at = ?, updated_at = ? "
                "WHERE candidate_id = ? AND job_key = ?",
                (state, platform, worker_id, attempt, lease, now, candidate_id, job_key),
            )
            self._event(conn, candidate_id, job_key, state, worker_id, f"takeover from {current}")
            return True, "claimed_takeover", self._fetch(conn, candidate_id, job_key)

    def _fetch(self, conn: sqlite3.Connection, candidate_id: str, job_key: str) -> dict[str, Any] | None:
        row = conn.execute(
            "SELECT * FROM application_reservations WHERE candidate_id = ? AND job_key = ?",
            (candidate_id, job_key),
        ).fetchone()
        return dict(row) if row else None

    def transition(
        self,
        candidate_id: str,
        job_key: str,
        new_state: str,
        *,
        worker_id: str = "",
        reason: str = "",
        evidence: str = "",
        extend_lease_sec: int | None = None,
    ) -> dict[str, Any]:
        """Move a reservation forward; raises :class:`ReservationError` on illegal moves."""
        new_state = (new_state or "").upper()
        if new_state not in STATES:
            raise ReservationError(f"unknown state {new_state!r}")
        now = time.time()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM application_reservations WHERE candidate_id = ? AND job_key = ?",
                (candidate_id, job_key),
            ).fetchone()
            if row is None:
                raise ReservationError(f"no reservation for {candidate_id}/{job_key}")
            old = str(row["state"] or "").upper()
            if not transition_allowed(old, new_state):
                raise ReservationError(f"illegal transition {old} -> {new_state}")
            lease = float(row["lease_expires_at"] or 0)
            if new_state in ACTIVE_STATES:
                lease = now + extend_lease_sec if extend_lease_sec else max(lease, now + DEFAULT_LEASE_SEC)
            elif new_state in POST_SUBMIT_STATES or new_state in BLOCKING_STATES:
                lease = 0.0
            conn.execute(
                "UPDATE application_reservations SET state = ?, updated_at = ?, lease_expires_at = ?, "
                "reason = CASE WHEN ? != '' THEN ? ELSE reason END, "
                "evidence = CASE WHEN ? != '' THEN ? ELSE evidence END, "
                "worker_id = CASE WHEN ? != '' THEN ? ELSE worker_id END "
                "WHERE candidate_id = ? AND job_key = ?",
                (new_state, now, lease, reason, reason[:300], evidence, evidence[:500], worker_id, worker_id,
                 candidate_id, job_key),
            )
            self._event(conn, candidate_id, job_key, new_state, worker_id, reason or evidence)
            out = self._fetch(conn, candidate_id, job_key)
            return out or {}

    def release(self, candidate_id: str, job_key: str, *, worker_id: str = "", state: str = FAILED_RECOVERABLE,
                reason: str = "") -> dict[str, Any]:
        """End a claim after a pre-submission failure so a later run may retry it."""
        if state not in {FAILED_RECOVERABLE, FAILED_PERMANENT, EXPIRED, DUPLICATE}:
            raise ReservationError("release must target a non-active state")
        return self.transition(candidate_id, job_key, state, worker_id=worker_id, reason=reason)

    def events(self, candidate_id: str, job_key: str, limit: int = 50) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM application_reservation_events WHERE candidate_id = ? AND job_key = ? "
                "ORDER BY id DESC LIMIT ?",
                (candidate_id, job_key, int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def counts(self) -> dict[str, int]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT state, COUNT(*) AS n FROM application_reservations GROUP BY state").fetchall()
            return {str(r["state"]): int(r["n"]) for r in rows}
        finally:
            conn.close()

    def list_rows(self, state: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            if state:
                rows = conn.execute(
                    "SELECT * FROM application_reservations WHERE state = ? ORDER BY updated_at DESC LIMIT ?",
                    (state.upper(), int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM application_reservations ORDER BY updated_at DESC LIMIT ?", (int(limit),)
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def reconcile(self, candidate_id: str, job_key: str, *, worker_id: str = "", evidence: str = "",
                  submitted: bool) -> dict[str, Any]:
        """Resolve an ``UNKNOWN_PENDING_REVIEW`` row with trusted evidence."""
        cur = self.get(candidate_id, job_key)
        if not cur:
            raise ReservationError("no reservation to reconcile")
        target = VERIFIED_SUBMITTED if submitted else FAILED_RECOVERABLE
        if submitted and str(cur.get("state") or "").upper() == FAILED_RECOVERABLE:
            # Allow human-intervention / external confirmation reconciliation to upgrade a
            # previously released pre-submit failure directly to VERIFIED_SUBMITTED.
            now = time.time()
            with self._tx() as conn:
                conn.execute(
                    "UPDATE application_reservations SET state = ?, updated_at = ?, lease_expires_at = 0.0, "
                    "reason = 'reconciled', evidence = CASE WHEN ? != '' THEN ? ELSE evidence END, "
                    "worker_id = CASE WHEN ? != '' THEN ? ELSE worker_id END "
                    "WHERE candidate_id = ? AND job_key = ?",
                    (VERIFIED_SUBMITTED, now, evidence, evidence[:500], worker_id, worker_id, candidate_id, job_key),
                )
                self._event(conn, candidate_id, job_key, VERIFIED_SUBMITTED, worker_id, f"reconciled:{evidence}")
                return self._fetch(conn, candidate_id, job_key) or {}
        return self.transition(candidate_id, job_key, target, worker_id=worker_id, evidence=evidence,
                               reason="reconciled")


def open_store(root: str | Path | None = None) -> ReservationStore:
    return ReservationStore(store_path(root))


# --------------------------------------------------------------------------- runner glue

def claim_for_run(
    *,
    candidate_id: str,
    job_key: str,
    platform: str = "",
    worker_id: str = "",
    root: str | Path | None = None,
) -> tuple[bool, str]:
    """Runner-facing claim helper: disabled → always allowed; store failure → fail open.

    Reservations are a duplicate guard, never a reason to abort a campaign; a missing or
    locked DB must not stop applications.  Callers log the returned reason.
    """
    if not enabled() or not candidate_id or not job_key:
        return True, "disabled"
    try:
        ok, reason, _row = open_store(root).claim(
            candidate_id, job_key, platform=platform, worker_id=worker_id
        )
        return ok, reason
    except Exception as exc:  # pragma: no cover - defensive
        return True, f"store_error:{type(exc).__name__}"


def finish_for_run(
    *,
    candidate_id: str,
    job_key: str,
    new_state: str,
    worker_id: str = "",
    reason: str = "",
    evidence: str = "",
    root: str | Path | None = None,
) -> bool:
    """Runner-facing transition helper; never raises."""
    if not enabled() or not candidate_id or not job_key:
        return False
    try:
        open_store(root).transition(
            candidate_id, job_key, new_state, worker_id=worker_id, reason=reason, evidence=evidence
        )
        return True
    except Exception:
        return False


def outcome_to_state(status: str, reason: str = "") -> str:
    """Map a driver result ``(status, reason)`` to the durable lifecycle state."""
    st = (status or "").strip().lower()
    rsn = (reason or "").lower()
    if st == "submitted":
        return VERIFIED_SUBMITTED
    if st in {"submission_unknown", "needs_review"} or "after_submit" in rsn:
        return UNKNOWN_PENDING_REVIEW
    if st == "failed":
        if "has been closed" in rsn or "timeout" in rsn or "closed" in rsn:
            return FAILED_RECOVERABLE
        return FAILED_RECOVERABLE
    if st == "skipped":
        if "expired" in rsn or "no longer" in rsn:
            return EXPIRED
        if "already_applied" in rsn:
            return DUPLICATE
        return FAILED_RECOVERABLE
    if st == "ready":
        return READY_TO_SUBMIT
    return FAILED_RECOVERABLE
