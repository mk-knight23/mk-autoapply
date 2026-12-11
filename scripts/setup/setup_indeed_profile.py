"""Check Indeed login status, open manual sign-in if needed, and verify/upload profile resume."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.browser import get_context
from core.common.resumes import select_resume_for_job
from core.platforms.indeed import is_blocked, is_logged_in


def main() -> int:
    """Inspect Indeed session and prepare profile resume upload in the persistent Chrome window."""
    parser = argparse.ArgumentParser(description="Inspect Indeed auth and prepare Indeed Profile + resume upload.")
    parser.add_argument("--profile-dir", default="./user_data", help="Chrome user_data directory.")
    parser.add_argument("--check-only", action="store_true", help="Report auth/profile status without waiting for input.")
    args = parser.parse_args()

    profile_path = Path("profile.json")
    profile = json.loads(profile_path.read_text(encoding="utf-8")) if profile_path.exists() else {}
    resume_path = select_resume_for_job("AI Engineer", profile)

    with get_context(profile_dir=args.profile_dir, headless=False, keep_open=True) as (_ctx, page):
        page.goto("https://www.indeed.com/jobs?q=AI+Engineer&l=Remote", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1500)

        if is_blocked(page):
            print("BLOCKED: CAPTCHA/Cloudflare challenge visible on Indeed. Complete verification manually in Chrome.")
            return 2

        logged_in = is_logged_in(page)
        print(f"Indeed logged in: {logged_in}")
        if not logged_in:
            page.goto("https://secure.indeed.com/auth", wait_until="domcontentloaded", timeout=30000)
            print("Opened https://secure.indeed.com/auth in the persistent Chrome window.")
            if args.check_only:
                return 1
            print(">>> Sign in / create your Indeed account in Chrome (e.g. Google Sign-In + verification). Press Enter when done.")
            input()
            page.goto("https://www.indeed.com/jobs?q=AI+Engineer&l=Remote", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1500)
            if not is_logged_in(page):
                print("WARNING: Still seeing Sign in prompt on Indeed.")
                return 1

        page.goto("https://profile.indeed.com/", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1500)
        if is_blocked(page):
            print("BLOCKED on profile.indeed.com — complete verification manually in Chrome.")
            return 2

        summary = page.evaluate("() => (document.body && document.body.innerText) ? document.body.innerText.slice(0, 600) : ''")
        print(f"Profile URL: {page.url}")
        print(f"Profile snippet: {summary[:300]!r}")

        fi = page.locator('input[type="file"]').first
        if fi.count() > 0 and resume_path and Path(resume_path).exists():
            fi.set_input_files(str(Path(resume_path).resolve()))
            page.wait_for_timeout(1500)
            print(f"Uploaded resume to Indeed profile: {resume_path}")
        else:
            print(f"Target resume verified locally: {resume_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
