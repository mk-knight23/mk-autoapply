#!/usr/bin/env python3
"""Owner console for human-in-the-loop interventions (MK AutoApply).

Examples:
    python scripts/ops/human_intervention.py --candidate MK-0002 list
    python scripts/ops/human_intervention.py --candidate MK-0002 show INT-...
    python scripts/ops/human_intervention.py --candidate MK-0002 say "done"
    python scripts/ops/human_intervention.py --candidate MK-0002 say "skip this application"
    python scripts/ops/human_intervention.py --candidate MK-0002 say "pause everything"
    python scripts/ops/human_intervention.py --candidate MK-0002 resume INT-...
    python scripts/ops/human_intervention.py --candidate MK-0002 pause-all

The console writes only intervention records — it never touches an application.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def _resolve_state(args: argparse.Namespace) -> None:
    if args.state_dir:
        os.environ["MK_INTERVENTION_ROOT"] = str(Path(args.state_dir).expanduser())
        return
    if os.environ.get("MK_INTERVENTION_ROOT"):
        return
    data_dir = Path(args.data_dir).expanduser() if args.data_dir else Path.home() / "mk-autoapply-data"
    cand = args.candidate or os.environ.get("MK_CANDIDATE") or "MK-0002"
    os.environ["MK_INTERVENTION_ROOT"] = str(data_dir / "candidates" / cand / "logs" / "interventions")


def main() -> int:
    ap = argparse.ArgumentParser(description="Human intervention console (MK AutoApply)")
    ap.add_argument("--candidate", default=None, help="Candidate id (default MK-0002 or $MK_CANDIDATE)")
    ap.add_argument("--data-dir", default=None, help="Candidate data root (default ~/mk-autoapply-data)")
    ap.add_argument("--state-dir", default=None, help="Override the interventions directory")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="List pending interventions")
    p_show = sub.add_parser("show", help="Show one intervention record")
    p_show.add_argument("id")
    p_res = sub.add_parser("resume", help="Mark resolved (owner finished the manual step)")
    p_res.add_argument("id")
    p_skip = sub.add_parser("skip", help="Skip this application")
    p_skip.add_argument("id")
    p_close = sub.add_parser("close", help="Close the protected tab (explicit owner action)")
    p_close.add_argument("id")
    p_retry = sub.add_parser("retry")
    p_retry.add_argument("id")
    p_say = sub.add_parser("say", help="Natural-language owner command (done / wait / skip / pause everything ...)")
    p_say.add_argument("text", nargs="+")
    sub.add_parser("pause-all")
    sub.add_parser("resume-all")
    sub.add_parser("config", help="Print the effective configuration")
    sub.add_parser("log", help="Show the notification log tail")
    p_log = sub.add_parser("notify-test")
    p_log.add_argument("table", nargs="?", default="test")

    args = ap.parse_args()
    _resolve_state(args)

    from core.common import human_intervention as HI

    cmd = args.cmd
    if cmd == "list":
        recs = HI.pending()
        print(HI.pending_summary())
        for r in recs:
            print(json.dumps({k: r.get(k) for k in ("id", "platform", "company", "job_title", "issue_type",
                                                    "status", "tab_ref", "tab_url", "created_at")}, ensure_ascii=False))
        return 0
    if cmd == "show":
        rec = HI.get(args.id)
        print(json.dumps(rec, indent=1, ensure_ascii=False) if rec else "not found")
        return 0 if rec else 2
    if cmd == "say":
        res = HI.apply_command(" ".join(args.text))
        print(json.dumps(res, indent=1, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    if cmd in {"resume", "skip", "close", "retry"}:
        status = {"resume": "resolved", "retry": "resolved", "skip": "skipped", "close": "closed"}[cmd]
        resolution = {"resume": "human_done", "retry": "human_retry", "skip": "human_skip",
                      "close": "human_close"}[cmd]
        rec = HI.get(args.id)
        if not rec:
            print("not found")
            return 2
        HI.update(args.id, status=status, resolution=resolution, resolved_at=HI._now_iso())
        if cmd == "close":
            HI.close_protected_tab(str(rec.get("tab_ref") or ""), str(rec.get("tab_id") or ""))
        print(f"{cmd}: {args.id} -> {status}")
        return 0
    if cmd == "pause-all":
        HI.pause_all("owner command")
        print("paused: all automation (protected tabs remain open)")
        return 0
    if cmd == "resume-all":
        n = HI.resume_all()
        print(f"resumed {n} intervention(s); pause-all cleared")
        return 0
    if cmd == "config":
        print(json.dumps(HI.config(), indent=1, sort_keys=True))
        print("state_dir:", HI.state_dir())
        return 0
    if cmd == "log":
        p = HI.state_dir() / "notifications.log"
        if p.is_file():
            lines = p.read_text("utf-8").strip().splitlines()[-40:]
            print("\n".join(lines))
        else:
            print("no notifications yet")
        return 0
    if cmd == "notify-test":
        HI._desktop_notify("MK AutoApply — test notification", f"human intervention channel ok ({args.table})")
        print("sent")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
