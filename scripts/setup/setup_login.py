"""One-time manual login setup script for persistent Chrome profile."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.browser import get_context
from core.platforms.builtin import is_logged_in as builtin_is_logged_in
from core.platforms.dice import is_logged_in as dice_is_logged_in
from core.platforms.indeed import is_logged_in as indeed_is_logged_in
from core.platforms.mygreenhouse import is_logged_in as mygreenhouse_is_logged_in
from core.platforms.wellfound import is_logged_in

PLATFORM_URLS = {
    "wellfound": ("https://wellfound.com/login", "https://wellfound.com/jobs"),
    "linkedin": ("https://www.linkedin.com/login", "https://www.linkedin.com/jobs/"),
    "ziprecruiter": ("https://www.ziprecruiter.com/login", "https://www.ziprecruiter.com/jobs-search?search=AI+Engineer&location=United+States&refine_by_location_type=remote"),
    "indeed": ("https://secure.indeed.com/auth", "https://www.indeed.com/jobs?q=AI+Engineer&l=Remote"),
    "dice": ("https://www.dice.com/dashboard/login", "https://www.dice.com/jobs?q=AI+Engineer&filters.workplaceTypes=Remote&filters.easyApply=true"),
    "builtin": ("https://builtin.com/auth/login", "https://builtin.com/jobs/remote?search=AI+Engineer"),
    "mygreenhouse": ("https://my.greenhouse.io/dashboard", "https://my.greenhouse.io/profile"),
}


def parse_args() -> argparse.Namespace:
    """Parse command-line flags for manual login setup."""
    parser = argparse.ArgumentParser(description="Open headed Chrome for one-time manual login.")
    parser.add_argument(
        "--platform",
        choices=sorted(PLATFORM_URLS.keys()),
        default="wellfound",
        help="Platform login page to open (default: wellfound).",
    )
    parser.add_argument(
        "--profile-dir",
        default="./user_data",
        help="Path to persistent Chrome user_data directory (default: ./user_data).",
    )
    return parser.parse_args()


def main() -> int:
    """Open Chrome to the login page, wait for manual sign-in, and verify session."""
    args = parse_args()
    login_url, verify_url = PLATFORM_URLS[args.platform]

    with get_context(profile_dir=args.profile_dir, headless=False) as (ctx, _first_page):
        page = ctx.new_page()
        page.goto(login_url, wait_until="domcontentloaded", timeout=30000)
        page.bring_to_front()
        print(f">>> Log in manually to {args.platform} in the opened browser. Press Enter here when done.")
        input()

        page.goto(verify_url, wait_until="domcontentloaded", timeout=30000)
        title = page.title()
        if args.platform == "wellfound":
            login_in_nav = not is_logged_in(page)
        elif args.platform == "indeed":
            login_in_nav = not indeed_is_logged_in(page)
        elif args.platform == "dice":
            login_in_nav = not dice_is_logged_in(page)
        elif args.platform == "builtin":
            login_in_nav = not builtin_is_logged_in(page)
        elif args.platform == "mygreenhouse":
            login_in_nav = not mygreenhouse_is_logged_in(page)
        else:
            login_in_nav = page.locator('a:has-text("Sign in"), a:has-text("Log in"), a[href*="/login"]').count() > 0

        print(f"Page title: {title}")
        print(f"'Log in' / sign-in link in nav: {login_in_nav}")
        if not login_in_nav:
            print("Session verified and saved in user_data/.")
        else:
            print("Warning: Login prompt still detected. Re-run setup_login.py if session did not persist.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
