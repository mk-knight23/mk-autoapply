"""Read-only review list of the Wellfound account's active (Ongoing) applications.

The account is at Wellfound's active-application cap (275; 281 active on 2026-12-17), so
submissions fail until capacity frees up. This script lists what currently counts toward
the cap so the user can decide what (if anything) to withdraw. It NEVER withdraws,
archives or edits anything — it only reads the OngoingApplicationList query.

    .venv/bin/python scripts/ops/wellfound_active_apps.py
"""

from __future__ import annotations

import csv
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.common.browser import get_context  # noqa: E402
from core.platforms import wellfound  # noqa: E402

WELLFOUND_ACTIVE_CAP = 275


def main() -> int:
    with get_context(headless=False, keep_open=True, tab_domain="wellfound.com") as (_ctx, page):
        if "wellfound.com" not in (page.url or ""):
            page.goto("https://wellfound.com/jobs", wait_until="domcontentloaded", timeout=40000)
            page.wait_for_timeout(2000)
        items = wellfound.list_ongoing_applications(page)

    items.sort(key=lambda x: x["created_at"])  # oldest first — the natural withdrawal review order
    for item in items:
        item["created_at_iso"] = (
            datetime.fromtimestamp(item["created_at"]).strftime("%Y-%m-%d") if item["created_at"] else ""
        )

    out_json = ROOT / "logs" / "wellfound_active_apps.json"
    out_csv = ROOT / "logs" / "wellfound_active_apps.csv"
    out_json.write_text(json.dumps(items, indent=2), encoding="utf-8")
    with out_csv.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["application_id", "job_listing_id", "title", "company", "status", "created", "url"])
        for it in items:
            writer.writerow(
                [
                    it["id"],
                    it["job_listing_id"],
                    it["title"],
                    it["company"],
                    it["status"],
                    it["created_at_iso"],
                    f"https://wellfound.com/jobs/{it['job_listing_id']}" if it["job_listing_id"] else "",
                ]
            )

    status_counts: dict[str, int] = {}
    for it in items:
        status_counts[it["status"]] = status_counts.get(it["status"], 0) + 1
    print(f"Wellfound active applications: {len(items)} (account cap ~{WELLFOUND_ACTIVE_CAP})")
    print("By status: " + ", ".join(f"{k}={v}" for k, v in sorted(status_counts.items())))
    if items:
        print(f"Oldest: {items[0]['created_at_iso']} — {items[0]['title']} @ {items[0]['company']}")
        print(f"Newest: {items[-1]['created_at_iso']} — {items[-1]['title']} @ {items[-1]['company']}")
    print(f"Wrote {out_json} and {out_csv} (read-only; nothing was withdrawn)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
