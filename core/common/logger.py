"""CSV application audit logging, account-health logging, and structured runner logging."""

from __future__ import annotations

import csv
import json
import logging
import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path

from core.common.filelock import locked_path
from core.version import __version__

CSV_HEADERS = [
    "timestamp",
    "platform",
    "job_id",
    "title",
    "company",
    "url",
    "status",
    "reason",
    "application_id",
]

HEALTH_HEADERS = ["timestamp", "platform", "event", "detail"]

VALID_STATUSES = {
    "submitted",
    "skipped",
    "failed",
    "dry_run",
    "blocked",
    "awaiting_submit",
    "submission_unknown",
    "needs_review",
}
_CSV_LOCK = threading.Lock()
_EVENT_LOCK = threading.Lock()

_SECRET_RE = re.compile(
    r"(?i)\b(bearer\s+[A-Za-z0-9._-]+|sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{20,}|cookie\s*[:=]\s*[^\s;]+|password\s*[:=]\s*[^\s;]+|token\s*[:=]\s*[^\s;]+)"
)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def new_run_id() -> str:
    """Return a short unique identifier for correlating one orchestrator run."""
    return uuid.uuid4().hex[:12]


def sanitize_log_text(text: str) -> str:
    """Redact potential tokens, cookies, passwords, or email addresses from log messages."""
    cleaned = _SECRET_RE.sub("[REDACTED]", str(text or ""))
    cleaned = _EMAIL_RE.sub("[REDACTED_EMAIL]", cleaned)
    return cleaned


def _resolve_log_dir(log_dir: str) -> Path:
    if log_dir == "logs" and os.environ.get("MK_LOG_DIR"):
        return Path(os.environ["MK_LOG_DIR"])
    return Path(log_dir)


def log_event(
    *,
    run_id: str,
    platform: str,
    job_id: str,
    stage: str,
    result: str,
    failure_category: str = "",
    retry_count: int = 0,
    duration_ms: int | float | None = None,
    detail: str = "",
    log_dir: str = "logs",
) -> None:
    """Append a structured JSONL observability record without sensitive candidate data."""
    target_dir = _resolve_log_dir(log_dir)
    date_str = datetime.now().strftime("%Y%m%d")
    target = target_dir / f"events-{date_str}.jsonl"
    record = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "run_id": str(run_id or ""),
        "platform": str(platform or ""),
        "job_id": str(job_id or ""),
        "stage": str(stage or ""),
        "result": str(result or ""),
        "failure_category": sanitize_log_text(failure_category)[:120],
        "retry_count": int(retry_count),
        "duration_ms": round(float(duration_ms), 1) if duration_ms is not None else None,
        "detail": sanitize_log_text(detail)[:240],
    }
    with _EVENT_LOCK:
        target_dir.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


class _LazyFileHandler(logging.FileHandler):
    """FileHandler that defers creating parent directories and opening the file until first emit."""

    def __init__(self, filename: str | Path, encoding: str = "utf-8") -> None:
        self._lazy_path = Path(filename)
        super().__init__(filename, encoding=encoding, delay=True)

    def _open(self):  # type: ignore[override]
        self._lazy_path.parent.mkdir(parents=True, exist_ok=True)
        return super()._open()


def get_logger(name: str = "mk_auto_apply", log_dir: str = "logs") -> logging.Logger:
    """Return a structured logger writing to logs/runner-YYYYMMDD.log and stderr."""
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    log_path = _resolve_log_dir(log_dir)
    date_str = datetime.now().strftime("%Y%m%d")
    file_handler = _LazyFileHandler(log_path / f"runner-{date_str}.log", encoding="utf-8")
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    file_handler.setFormatter(formatter)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(logging.Formatter("%(levelname)s | %(message)s"))

    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    logger.propagate = False
    return logger


def log_application(
    platform: str,
    job_id: str,
    title: str,
    company: str,
    url: str,
    status: str,
    reason: str = "",
    application_id: str = "",
    csv_path: str = "applications.csv",
) -> None:
    """Append one application record to applications.csv, creating header if missing."""
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{status}'. Expected one of {sorted(VALID_STATUSES)}.")

    target = Path(csv_path)
    timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
    row = [
        timestamp,
        platform,
        str(job_id),
        title,
        company,
        url,
        status,
        reason,
        str(application_id),
    ]

    with _CSV_LOCK, locked_path(target):
        target.parent.mkdir(parents=True, exist_ok=True)
        needs_header = not target.exists() or target.stat().st_size == 0
        offset = target.stat().st_size if not needs_header else 0
        with target.open("a", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            if needs_header:
                writer.writerow(CSV_HEADERS)
            writer.writerow(row)

        # Preserve the legacy CSV schema. Byte ranges include the header on first write.
        # A provenance failure must never turn a recorded submission into a retry.
        try:
            record = {
                "version": __version__,
                "offset": offset,
                "end": target.stat().st_size,
                "timestamp": timestamp,
            }
            with target.with_suffix(target.suffix + ".versions.jsonl").open("a", encoding="utf-8") as versions:
                versions.write(json.dumps(record) + "\n")
        except OSError:
            logging.getLogger(__name__).warning("Application recorded without version metadata")

    # Persistent platform cooldowns (rate limit / account cap / security challenge):
    # a recorded result may start or extend a cooldown that scripts/run.py honours on the
    # next pass.  This is observability: it must never break ledger writes.
    try:
        from core.common import rate_limits

        _limits_path = (
            str(target.parent / "logs" / "platform_limits.json")
            if csv_path != "applications.csv"
            else None
        )
        rate_limits.observe_result(platform, status, reason, path=_limits_path)
    except Exception:  # pragma: no cover
        pass


def log_health(
    platform: str,
    event: str,
    detail: str = "",
    path: str = "logs/account_health.csv",
) -> None:
    """Append an account-health or checkpoint event to logs/account_health.csv."""
    target = _resolve_log_dir("logs") / "account_health.csv" if path == "logs/account_health.csv" else Path(path)
    timestamp = datetime.now().isoformat(timespec="seconds")
    row = [timestamp, platform, event, detail]

    with _CSV_LOCK, locked_path(target):
        target.parent.mkdir(parents=True, exist_ok=True)
        needs_header = not target.exists() or target.stat().st_size == 0
        with target.open("a", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            if needs_header:
                writer.writerow(HEALTH_HEADERS)
            writer.writerow(row)


def get_submitted_job_ids(platform: str, csv_path: str = "applications.csv") -> set[str]:
    """Return job_id strings already logged with status='submitted' for a platform."""
    target = Path(csv_path)
    if not target.exists():
        return set()

    submitted: set[str] = set()
    with _CSV_LOCK:
        with target.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                if row.get("platform") == platform and row.get("status") == "submitted":
                    job_id = (row.get("job_id") or "").strip()
                    if job_id:
                        submitted.add(job_id)
    return submitted
