"""Compare fixture histories using the main guard and V4 recovery rules."""

import csv
from pathlib import Path
from tempfile import TemporaryDirectory

from core.common.company_guard import guard_reason
from core.common.lifecycle import is_ambiguous_outcome

COLUMNS = ("company", "platform", "job_id", "title", "url", "status", "reason")
UNCERTAIN = {"submission_pending", "confirmation_check", "unknown_result", "unknown_result_after_submit"}


def recovery(record: dict) -> str:
    status = record["status"].strip().lower()
    if status in UNCERTAIN or is_ambiguous_outcome(status, record.get("reason", "")):
        return "reconcile"
    if status in {"submitted", "applied"}:
        return "confirmed"
    if status in {"in_progress", "claimed"}:
        return "hold"
    return "check_guard"


def write_history(path: Path, history: list[dict], *, conservative: bool) -> None:
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for item in history:
            if not isinstance(item, dict) or not all(isinstance(item.get(k, ""), str) for k in COLUMNS):
                raise ValueError("Expected string ledger fields")
            if not item.get("status", "").strip() or not (
                item.get("company", "").strip() or item.get("url", "").strip()
            ):
                raise ValueError("Expected history status and company or URL")
            if conservative:
                state = recovery(item)
                if state in {"reconcile", "hold"}:
                    item = dict(item, status="submission_unknown")
                elif state == "confirmed":
                    item = dict(item, status="submitted")
            writer.writerow(item)


def compare(rows: list[dict], histories: dict) -> dict:
    if not isinstance(histories, dict):
        raise ValueError("Expected histories keyed by candidate alias")
    result = {}
    for alias, history in histories.items():
        if not isinstance(alias, str) or not alias.strip() or not isinstance(history, list):
            raise ValueError("Invalid candidate history")
        with TemporaryDirectory() as folder:
            baseline, protected = Path(folder) / "baseline.csv", Path(folder) / "protected.csv"
            write_history(baseline, history, conservative=False)
            write_history(protected, history, conservative=True)
            checks = []
            for row in rows:
                if row["decision"] != "new":
                    continue
                args = dict(
                    company=row["employer"],
                    company_domain=row["employer_domain"],
                    title=row["title"],
                    url=row["url"],
                    job_id=row["requisition_id"],
                    platform=row["source"],
                )
                current = guard_reason(csv_path=baseline, **args)
                proposed = guard_reason(csv_path=protected, **args)
                checks.append(
                    dict(
                        index=row["index"],
                        baseline=current,
                        protected=proposed,
                        decision="blocked" if current else "review" if proposed else "unblocked",
                    )
                )
            result[alias] = dict(checks=checks, recovery=[recovery(item) for item in history])
    return result
