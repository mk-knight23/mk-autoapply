"""Launch the single persistent Google Chrome window used across all MK Auto Apply commands."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.browser import ensure_chrome_open, resolve_cdp_port

load_dotenv(ROOT_DIR / ".env")


def main() -> int:
    """Start persistent Chrome on --port, MK_CDP_PORT/PORT, or the 9222 fallback."""
    parser = argparse.ArgumentParser(description="Start the single persistent Chrome window.")
    parser.add_argument("--profile-dir", default="./user_data", help="Chrome user_data directory")
    parser.add_argument("--port", type=int, default=resolve_cdp_port(), help="Local CDP port (default: MK_CDP_PORT/PORT or 9222)")
    parser.add_argument("--url", default="https://wellfound.com/jobs", help="Initial URL if starting fresh")
    args = parser.parse_args()

    launched = ensure_chrome_open(profile_dir=args.profile_dir, port=args.port, initial_url=args.url)
    if launched:
        print(f"Started single persistent Chrome (port={args.port}, profile={args.profile_dir}).")
    else:
        print(f"Persistent Chrome is already open on port={args.port} — reusing existing window.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
