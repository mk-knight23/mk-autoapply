"""One-time / repeatable setup script to populate MyGreenhouse /profile from profile.json and resume.pdf."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.browser import get_context
from core.platforms.mygreenhouse import is_blocked, is_logged_in, setup_profile


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify login and populate MyGreenhouse /profile from profile.json.")
    parser.add_argument("--profile-dir", default="./user_data", help="Chrome user_data directory (default: ./user_data).")
    parser.add_argument("--check-only", action="store_true", help="Inspect login & profile state without editing.")
    args = parser.parse_args()

    prof_path = Path("profile.json")
    profile = json.loads(prof_path.read_text(encoding="utf-8")) if prof_path.exists() else {}

    with get_context(profile_dir=args.profile_dir, headless=False, keep_open=True, tab_domain="greenhouse.io") as (ctx, _first_page):
        page = ctx.new_page()
        try:
            page.goto("https://my.greenhouse.io/profile", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(2000)
            if is_blocked(page):
                print("BLOCKED: Visible CAPTCHA on my.greenhouse.io — complete verification manually in Chrome.")
                return 2
            if not is_logged_in(page):
                print("LOGIN_REQUIRED: Sign in manually to https://my.greenhouse.io/dashboard in Chrome, then re-run.")
                return 1
            if args.check_only:
                snippet = (page.locator("body").inner_text() or "")[:400].replace("\n", " | ")
                print(f"MyGreenhouse logged in | URL={page.url} | Snippet={snippet}")
                return 0
            res = setup_profile(page, profile)
            print(f"MyGreenhouse profile sync result: {json.dumps(res)}")
            return 0 if res.get("ok") else 1
        finally:
            try:
                page.close()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
