"""Exclude ambiguous submissions from every future run.

Some outcomes mean "the submit click probably landed, but we could not confirm it":
`captcha_after_submit`, `ashby_unknown_result_after_submit`, and any reason ending in
`_after_submit`. A missed application is recoverable; a duplicate is not — so these jobs
are marked completed in `queue_state.json` and never retried.

Run after any batch that produced such rows. Idempotent.

    .venv/bin/python scripts/exclude_ambiguous.py --dry
    .venv/bin/python scripts/exclude_ambiguous.py
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.common.queue_state import QueueState

AMBIGUOUS = {
    # The submit click landed and the outcome could not be read. Retrying risks a
    # duplicate, so these are excluded permanently.
    "captcha_after_submit",
    "ashby_unknown_result_after_submit",
    "ashby_no_confirmation",
    "unknown_result_after_submit",
    "timeout_after_submit",
}


def is_ambiguous(reason: str) -> bool:
    """True only for 'the submit probably landed but we could not confirm it'.

    Deliberately excludes `modal_incomplete_after_submit`: that means the form never
    completed, so no submit occurred and the job is safe — and worth — retrying.
    """
    return (reason or "").strip().lower() in AMBIGUOUS


def main() -> int:
    dry = "--dry" in sys.argv
    csv_path = ROOT / "applications.csv"
    if not csv_path.exists():
        print("applications.csv not found")
        return 2

    targets: dict[str, list[tuple[str, str]]] = {}
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            if is_ambiguous(row.get("reason") or ""):
                platform = (row.get("platform") or "").strip().lower()
                job_id = (row.get("job_id") or "").strip()
                if platform and job_id:
                    targets.setdefault(platform, []).append((job_id, (row.get("title") or "")[:50]))

    if not targets:
        print("No ambiguous outcomes found — nothing to exclude.")
        return 0

    state = QueueState(str(ROOT / "queue_state.json"))
    total = 0
    for platform, items in targets.items():
        seen = state.completed(platform)
        new = [i for i in items if i[0] not in seen]
        print(f"{platform}: {len(items)} ambiguous rows, {len(new)} not yet excluded")
        for job_id, title in new:
            print(f"  {'would exclude' if dry else 'excluded'}: {job_id}  {title}")
            if not dry:
                state.mark_completed(platform, job_id)
            total += 1

    print(f"\n{'would exclude' if dry else 'excluded'} {total} jobs.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
