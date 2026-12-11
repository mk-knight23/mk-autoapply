"""CSV application audit logging, account-health logging, and structured runner logging."""

from __future__ import annotations

import csv
import logging
import threading
from datetime import datetime
from pathlib import Path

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

VALID_STATUSES = {"submitted", "skipped", "failed", "dry_run", "blocked", "awaiting_submit"}
_CSV_LOCK = threading.Lock()


def get_logger(name: str = "mk_auto_apply", log_dir: str = "logs") -> logging.Logger:
    """Return a structured logger writing to logs/runner-YYYYMMDD.log and stderr."""
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    log_path = Path(log_dir)
    log_path.mkdir(parents=True, exist_ok=True)
    date_str = datetime.now().strftime("%Y%m%d")
    file_handler = logging.FileHandler(log_path / f"runner-{date_str}.log", encoding="utf-8")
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
    timestamp = datetime.now().isoformat(timespec="seconds")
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

    with _CSV_LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        needs_header = not target.exists() or target.stat().st_size == 0
        with target.open("a", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            if needs_header:
                writer.writerow(CSV_HEADERS)
            writer.writerow(row)


def log_health(
    platform: str,
    event: str,
    detail: str = "",
    path: str = "logs/account_health.csv",
) -> None:
    """Append an account-health or checkpoint event to logs/account_health.csv."""
    target = Path(path)
    timestamp = datetime.now().isoformat(timespec="seconds")
    row = [timestamp, platform, event, detail]

    with _CSV_LOCK:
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
