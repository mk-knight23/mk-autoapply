"""Bounded, read-only live compatibility probe for a lightweight engine.

Loads ONE public URL (no login, no form fill, no clicks, no submission), extracts the title,
visible text length and JSON-LD presence, prints JSON and shuts the engine down. Intended for
public careers/vacancy pages only; never point it at candidate-authenticated pages.

Usage:
    .venv/bin/python scripts/ops/probe_engine_live.py lightpanda https://job-boards.greenhouse.io/anthropic/jobs/5437172008
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.automation.engines import create_engine  # noqa: E402
from core.automation.engines.process_manager import BrowserProcessManager  # noqa: E402

EXTRACT_JS = """(() => ({
  title: document.title,
  text_len: document.body ? document.body.innerText.length : 0,
  headings: Array.from(document.querySelectorAll('h1,h2')).slice(0, 5).map(h => h.innerText.trim()).filter(Boolean),
  json_ld: document.querySelectorAll('script[type="application/ld+json"]').length,
  links: document.querySelectorAll('a[href]').length,
  forms: document.querySelectorAll('form').length,
  apply_links: Array.from(document.querySelectorAll('a[href]')).filter(a =>
      /apply|job|career/i.test(a.href)).slice(0, 5).map(a => a.href),
}))()"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("engine", choices=["lightpanda", "obscura", "moli", "chrome_headless", "firefox", "webkit", "playwright_chromium"])
    ap.add_argument("url")
    ap.add_argument("--run-root", default="")
    ap.add_argument("--screenshot", action="store_true", help="capture a PNG screenshot (capability check)")
    args = ap.parse_args()

    run_root = Path(args.run_root) if args.run_root else Path.home() / ".mk-autoapply-eval" / "run" / f"live-probe-{time.strftime('%Y%m%d-%H%M%S')}"
    run_root.mkdir(parents=True, exist_ok=True)
    manager = BrowserProcessManager(root=run_root)
    kwargs = {"manager": manager, "profile_dir": run_root / "profiles" / args.engine,
              "log_path": run_root / "logs" / f"{args.engine}.log"}
    engine = None
    out: dict = {"engine": args.engine, "url": args.url}
    try:
        engine = create_engine(args.engine, **kwargs)
        engine.initialize()
        engine.connect()
        page = engine.new_page()
        t0 = time.perf_counter()
        engine.navigate(page, args.url, timeout=25.0)
        engine.wait_for_ready(page, timeout=6.0)
        out["load_sec"] = round(time.perf_counter() - t0, 3)
        out["extract"] = engine.evaluate_javascript(page, EXTRACT_JS)
        if args.screenshot:
            import struct

            shot = run_root / "shots" / f"{args.engine}.png"
            try:
                engine.capture_screenshot(page, str(shot))
                raw = shot.read_bytes()
                width = height = 0
                if len(raw) > 24 and raw[:8] == b"\x89PNG\r\n\x1a\n":
                    width, height = struct.unpack(">II", raw[16:24])
                out["screenshot"] = {"bytes": len(raw), "width": width, "height": height,
                                     "path_rel": f"shots/{args.engine}.png"}
            except Exception as exc:  # noqa: BLE001 - capability check reports the error
                out["screenshot"] = {"error": f"{type(exc).__name__}: {str(exc)[:160]}"}
        out["usage"] = engine.get_resource_usage()
        out["ok"] = bool((out["extract"] or {}).get("title"))
    except Exception as exc:  # noqa: BLE001
        out["ok"] = False
        out["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        if engine is not None:
            out["shutdown"] = engine.shutdown()
    print(json.dumps(out, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
