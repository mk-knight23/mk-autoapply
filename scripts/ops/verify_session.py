"""Verify saved platform sessions in user_data/ (Wellfound, ZipRecruiter, Indeed, Dice, BuiltIn)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.browser import get_context, session_is_alive
from core.platforms.builtin import build_search_url as bi_url, is_blocked as bi_is_blocked, is_logged_in as bi_is_logged_in
from core.platforms.dice import build_search_url as dice_url, is_blocked as dice_is_blocked, is_logged_in as dice_is_logged_in
from core.platforms.indeed import is_blocked as indeed_is_blocked, is_logged_in as indeed_is_logged_in
from core.platforms.mygreenhouse import is_blocked as mg_is_blocked, is_logged_in as mg_is_logged_in
from core.platforms.ziprecruiter import is_cloudflare_challenge as zr_is_blocked


def check_platform(platform: str) -> bool:
    """Inspect live authentication and block status for a given platform."""
    with get_context(headless=False, keep_open=True) as (ctx, _first_page):
        page = ctx.new_page()
        try:
            if platform == "wellfound":
                alive = session_is_alive(page)
                print(f"[wellfound] URL={page.url} | Title={page.title()} | ALIVE={alive}")
                return alive
            if platform == "indeed":
                page.goto("https://www.indeed.com/jobs?q=AI+Engineer&l=Remote", wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(1500)
                blocked = indeed_is_blocked(page)
                alive = (not blocked) and indeed_is_logged_in(page)
                print(f"[indeed] URL={page.url} | Title={page.title()} | BLOCKED={blocked} | ALIVE={alive}")
                return alive
            if platform == "ziprecruiter":
                page.goto("https://www.ziprecruiter.com/jobs-search?search=AI+Engineer&location=United+States&refine_by_location_type=remote", wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(1500)
                blocked = zr_is_blocked(page)
                sign_in = page.locator('a:has-text("Sign In"), a[href*="/login"]').count() > 0
                alive = (not blocked) and (not sign_in)
                print(f"[ziprecruiter] URL={page.url} | Title={page.title()} | BLOCKED={blocked} | ALIVE={alive}")
                return alive
            if platform == "dice":
                page.goto(dice_url(), wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(1500)
                blocked = dice_is_blocked(page)
                alive = (not blocked) and dice_is_logged_in(page)
                print(f"[dice] URL={page.url} | Title={page.title()} | BLOCKED={blocked} | ALIVE={alive}")
                return alive
            if platform == "builtin":
                page.goto(bi_url(), wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(1500)
                blocked = bi_is_blocked(page)
                alive = (not blocked) and bi_is_logged_in(page)
                print(f"[builtin] URL={page.url} | Title={page.title()} | BLOCKED={blocked} | ALIVE={alive}")
                return alive
            if platform == "mygreenhouse":
                page.goto("https://my.greenhouse.io/dashboard", wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(1500)
                blocked = mg_is_blocked(page)
                alive = (not blocked) and mg_is_logged_in(page)
                print(f"[mygreenhouse] URL={page.url} | Title={page.title()} | BLOCKED={blocked} | ALIVE={alive}")
                return alive
        finally:
            try:
                page.close()
            except Exception:
                pass
    return False


def main() -> int:
    """CLI entry point for checking one or all platform browser sessions."""
    parser = argparse.ArgumentParser(description="Verify persistent Chrome sessions across platforms.")
    parser.add_argument(
        "--platform",
        choices=["wellfound", "ziprecruiter", "indeed", "dice", "builtin", "mygreenhouse", "all"],
        default="wellfound",
        help="Target platform to inspect (default: wellfound).",
    )
    args = parser.parse_args()

    targets = ["wellfound", "ziprecruiter", "indeed", "dice", "builtin", "mygreenhouse"] if args.platform == "all" else [args.platform]
    ok = True
    for plat in targets:
        if not check_platform(plat):
            print(f"SESSION NOT READY ({plat}) — run .venv/bin/python scripts/setup_login.py --platform {plat}")
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
