"""Bridge between semantic form snapshots and the live form filler (behind ``MK_SEMANTIC_FORMS=1``).

When enabled, ``core.common.form_filler.fill_form_fields`` captures a semantic snapshot of the
page before filling and audits a fresh snapshot afterwards. The audit is **diagnostic only** —
it never changes answers, never fills or clicks anything, and never alters the fill result.
It records:

  * classified controls (canonical key, confidence, sensitive/needs_review flags),
  * required controls that still have no value after the pass,
  * unknown / sensitive questions for candidate review,
  * controls added or removed between the two snapshots (conditional fields, re-renders).

Output: one JSON line per audit in ``logs/forms/snapshot_audit.jsonl`` (override directory with
``MK_FORMS_AUDIT_DIR``). Snapshots never store personal values — only ``has_value``/length.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from core.forms.classifier import classify_field
from core.forms.snapshot import FormSnapshot, SnapshotTracker, refresh_needed, snapshot_page

ENV_FLAG = "MK_SEMANTIC_FORMS"
AUDIT_ENV_DIR = "MK_FORMS_AUDIT_DIR"
DEFAULT_AUDIT_DIR = "logs/forms"


def semantic_forms_enabled() -> bool:
    return os.environ.get(ENV_FLAG, "").strip().lower() in {"1", "true", "yes", "on"}


def capture(page: Any) -> tuple[SnapshotTracker, FormSnapshot] | tuple[None, None]:
    """Take the pre-fill snapshot; never raises."""
    try:
        tracker = SnapshotTracker()
        snap = snapshot_page(page, tracker=tracker)
        return tracker, snap
    except Exception:
        return None, None


def _sig(el: Any) -> str:
    return "|".join([
        str(getattr(el, "role", "")).lower(),
        str(getattr(el, "field_type", "")).lower(),
        (str(getattr(el, "label", "") or getattr(el, "name", ""))).strip().lower()[:80],
    ])


def audit_snapshot(snapshot: FormSnapshot) -> dict[str, Any]:
    """Pure summary of a snapshot: unfilled required, unknown, sensitive, classified rows."""
    rows: list[dict[str, Any]] = []
    unfilled_required: list[dict[str, Any]] = []
    unknown: list[dict[str, Any]] = []
    sensitive: list[dict[str, Any]] = []
    for el in snapshot.elements:
        if not el.visible or not el.enabled:
            continue
        if str(el.role).lower() in {"button", "link"}:
            continue
        if str(el.field_type).lower() == "hidden":
            continue
        cls = classify_field(el)
        row = {
            "ref": el.ref,
            "role": el.role,
            "label": (el.label or el.name)[:160],
            "field_type": el.field_type,
            "required": bool(el.required),
            "has_value": bool(el.has_value),
            "canonical_key": cls.canonical_key,
            "confidence": cls.confidence,
            "sensitive": cls.sensitive,
            "needs_review": cls.needs_review,
            "reason": cls.reason,
        }
        rows.append(row)
        if el.required and not el.has_value:
            unfilled_required.append(row)
        if cls.needs_review:
            unknown.append(row)
        if cls.sensitive:
            sensitive.append(row)
    return {
        "url": snapshot.url,
        "generation": snapshot.generation,
        "elements": len(rows),
        "rows": rows,
        "unfilled_required": unfilled_required,
        "unknown": unknown,
        "sensitive": sensitive,
    }


def _change_signature(snapshot: FormSnapshot) -> set[str]:
    return {_sig(el) for el in snapshot.elements if el.visible and el.enabled}


def finish_audit(
    page: Any,
    *,
    tracker: SnapshotTracker | None,
    pre_snapshot: FormSnapshot | None,
    outcome: tuple[bool, int, str] | None,
    job_title: str = "",
    company: str = "",
    audit_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Take a fresh post-fill snapshot and write one audit record. Never raises."""
    try:
        if tracker is None or pre_snapshot is None:
            return {"skipped": "no_pre_snapshot"}
        if refresh_needed(pre_snapshot, tracker):
            # page changed since capture; a fresh snapshot is still taken below
            pass
        tracker.on_dom_mutation()
        post = snapshot_page(page, tracker=tracker)
        summary = audit_snapshot(post)
        pre_sigs = _change_signature(pre_snapshot)
        post_sigs = _change_signature(post)
        ok, filled, reason = outcome if outcome else (None, 0, "")
        record: dict[str, Any] = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "job_title": str(job_title or "")[:120],
            "company": str(company or "")[:120],
            "fill_ok": ok,
            "filled": int(filled or 0),
            "skip_reason": str(reason or "")[:200],
            "pre_elements": len(pre_snapshot.elements),
            "post_elements": len(post.elements),
            "added_fields": sorted(post_sigs - pre_sigs)[:20],
            "removed_fields": sorted(pre_sigs - post_sigs)[:20],
            "elements": summary["elements"],
            "unfilled_required": [r["label"] for r in summary["unfilled_required"]][:30],
            "unfilled_required_count": len(summary["unfilled_required"]),
            "sensitive": [r["label"] for r in summary["sensitive"]][:30],
            "unknown": [r["label"] for r in summary["unknown"]][:30],
            "unknown_count": len(summary["unknown"]),
            "controls": summary["rows"][:80],
        }
        out_dir = Path(audit_dir or os.environ.get(AUDIT_ENV_DIR) or DEFAULT_AUDIT_DIR)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            with (out_dir / "snapshot_audit.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            record["audit_file"] = str(out_dir / "snapshot_audit.jsonl")
        except OSError:
            pass
        return record
    except Exception as exc:  # noqa: BLE001 - audit must never break form filling
        return {"error": f"{type(exc).__name__}: {exc}"[:200]}
