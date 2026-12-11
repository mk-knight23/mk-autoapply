"""Serve the compiled MK AutoApply showcase website and live CSV/telemetry JSON API."""

from __future__ import annotations

import argparse
import json
import mimetypes
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.web.build_web_data import build_overview_payload, query_applications

DIST_DIR = ROOT_DIR / "web" / "dist"


class AutoApplyWebHandler(BaseHTTPRequestHandler):
    """Handle live telemetry JSON endpoints and static web/dist assets."""

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def _send_json(self, payload: dict, status: int = 200) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_static(self, rel_path: str) -> None:
        clean = rel_path.lstrip("/").split("?")[0] or "index.html"
        target = (DIST_DIR / clean).resolve()
        dist_root = DIST_DIR.resolve()
        if not str(target).startswith(str(dist_root)) or not target.is_file():
            target = dist_root / "index.html"
        if not target.is_file():
            self.send_error(404, "web/dist not built yet. Run: cd web && npm run build")
            return
        mime, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api/overview":
            self._send_json(build_overview_payload(ROOT_DIR))
            return
        if parsed.path == "/api/applications":
            qs = parse_qs(parsed.query)
            limit = min(500, max(1, int((qs.get("limit") or ["120"])[0])))
            offset = max(0, int((qs.get("offset") or ["0"])[0]))
            res = query_applications(
                ROOT_DIR,
                platform=(qs.get("platform") or [""])[0],
                status=(qs.get("status") or [""])[0],
                day=(qs.get("day") or [""])[0],
                q=(qs.get("q") or [""])[0],
                limit=limit,
                offset=offset,
            )
            self._send_json(res)
            return
        if parsed.path == "/api/health":
            self._send_json({"ok": True, "distExists": DIST_DIR.is_dir()})
            return
        self._send_static(parsed.path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run MK AutoApply showcase web server.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host")
    parser.add_argument("--port", type=int, default=8787, help="Bind port (default 8787)")
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), AutoApplyWebHandler)
    print(f"MK AutoApply website serving at http://{args.host}:{args.port} (Live API + web/dist)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down web server.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
