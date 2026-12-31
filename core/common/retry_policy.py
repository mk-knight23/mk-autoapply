"""Failure classification and retry exclusion policies across platforms."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from core.common.lifecycle import is_ambiguous_outcome

_PERMANENT_ATS_MARKERS = (
    "captcha",
    "email_verification",
    "antibot",
    "no_confirmation",
    "unknown_result",
    "submission_unknown",
    "expired_posting",
)


def build_ats_exclusion_set(
    csv_path: str | Path,
    answers: dict[str, str],
    profile: dict[str, Any],
) -> set[str]:
    """Return job IDs that must not be retried in an ATS overflow run."""
    excluded: set[str] = set()
    target = Path(csv_path)
    if not target.exists():
        return excluded

    retry_counts: dict[str, int] = {}
    req_counts: dict[str, int] = {}
    with target.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if (row.get("platform") or "").strip().lower() != "ats":
                continue
            status = (row.get("status") or "").strip().lower()
            reason = (row.get("reason") or "").strip()
            reason_low = reason.lower()
            jid = str(row.get("job_id") or "").strip()
            if not jid:
                continue
            if is_ambiguous_outcome(status, reason) or any(k in reason_low for k in _PERMANENT_ATS_MARKERS):
                excluded.add(jid)
            elif "required_field_empty" in reason_low or "unanswered_required_question" in reason_low:
                req_counts[jid] = req_counts.get(jid, 0) + 1
                marker = "required_field_empty:" if "required_field_empty:" in reason_low else "unanswered_required_question:"
                idx = reason_low.find(marker)
                label = reason[idx + len(marker):].strip() if idx >= 0 else reason
                answerable = False
                try:
                    from core.common.answers import lookup as _bank_lookup
                    from core.common.form_filler import resolve_field_answer as _resolve

                    answerable = bool(_resolve(label, answers, profile) or _bank_lookup(label, answers))
                except Exception:
                    answerable = False
                if not answerable or req_counts[jid] >= 2:
                    excluded.add(jid)
            elif any(k in reason_low for k in ("validation", "no_submit_button")):
                retry_counts[jid] = retry_counts.get(jid, 0) + 1
                if retry_counts[jid] >= 2:
                    excluded.add(jid)
    return excluded
