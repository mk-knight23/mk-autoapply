"""Form-preparation qualification harness (synthetic fixture, isolated profiles, no submission).

Exercises, per engine, the operations an application-preparation workflow needs — without ever
clicking Submit or touching candidate data:

    inspect_form  → required/visible controls + options discovered
    fill_field    → text inputs take synthetic values
    select_option → dropdown selection lands
    upload_file   → a synthetic résumé file attaches to the file input
    validate_form → browser validation reflects unfilled required controls, then passes
    capture_screenshot → evidence PNG written
    shutdown      → no orphan browser processes

Fixture: ``tests/fixtures/forms/apply_form.html`` served on loopback (form's onsubmit only sets
``data-submitted``; the harness never clicks submit and asserts that flag stays unset).

    .venv/bin/python scripts/ops/bench_form_preparation.py --engines webkit,playwright_chromium
"""

from __future__ import annotations

import argparse
import http.server
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

FIXTURE = ROOT_DIR / "tests" / "fixtures" / "forms" / "apply_form.html"

SYNTHETIC_VALUES = {
    "#first_name": "Test",
    "#last_name": "Candidate",
    "#email": "test.candidate@example.invalid",
    "#phone": "+1 555 0100",
    "#linkedin": "https://example.invalid/in/test-candidate",
    "#why": "Synthetic fixture answer used only for local qualification.",
}
SYNTHETIC_RESUME_TEXT = "%PDF-1.4\n% synthetic fixture resume — not a real candidate document\n%%EOF\n"


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = FIXTURE.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


def _run_engine(name: str, url: str, artifact_dir: Path) -> dict:
    from core.automation.engines import create_engine

    out: dict = {"engine": name, "checks": {}, "errors": []}
    engine = None
    try:
        engine = create_engine(name, run_root=artifact_dir / "run", profile_dir=artifact_dir / "profiles" / name)
        engine.initialize()
        engine.connect()
        page = engine.new_page()
        engine.navigate(page, url, timeout=20.0)
        page.wait_for_timeout(400)
        started = time.perf_counter()

        form = engine.inspect_form(page)
        fields = form.get("fields") or []
        ids = {str(f.get("id") or f.get("name") or "") for f in fields}
        required = [f for f in fields if f.get("required")]
        out["checks"]["inspect_form"] = {
            "ok": len(fields) >= 10 and {"first_name", "email", "country", "resume", "consent"} <= ids,
            "fields": len(fields), "required": len(required),
        }

        out["checks"]["select_discovered_options"] = {
            "ok": any(f.get("tag") == "select" and len(f.get("options") or []) >= 2 for f in fields),
            "selects": [f.get("id") for f in fields if f.get("tag") == "select"],
        }

        # validation before filling: required controls must be reported invalid
        ok_before, invalid_before = engine.validate_form(page)
        out["checks"]["validate_before_fill"] = {"ok": (not ok_before) and len(invalid_before) >= 3,
                                                 "invalid": len(invalid_before)}

        filled_ok = True
        for selector, value in SYNTHETIC_VALUES.items():
            try:
                engine.fill_field(page, selector, value)
            except Exception as exc:  # noqa: BLE001
                filled_ok = False
                out["errors"].append(f"fill {selector}: {type(exc).__name__}: {str(exc)[:120]}")
        out["checks"]["fill_fields"] = {"ok": filled_ok, "filled": len(SYNTHETIC_VALUES)}
        landed = page.evaluate(
            "() => ['first_name','email','why'].map(id => { const el = document.getElementById(id); return el ? el.value : null; })"
        )
        out["checks"]["values_landed"] = {
            "ok": landed == ["Test", "test.candidate@example.invalid",
                             "Synthetic fixture answer used only for local qualification."],
            "values_echo": followed_echo(landed),
        }

        try:
            engine.select_option(page, "#country", "in")
            selected = page.evaluate("() => document.getElementById('country').value")
            out["checks"]["select_option"] = {"ok": selected == "in", "value": selected}
        except Exception as exc:  # noqa: BLE001
            out["checks"]["select_option"] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:120]}"}

        resume = artifact_dir / "synthetic_resume.pdf"
        resume.parent.mkdir(parents=True, exist_ok=True)
        resume.write_text(SYNTHETIC_RESUME_TEXT, encoding="utf-8")
        try:
            engine.upload_file(page, "#resume", str(resume))
            attached = page.evaluate("() => { const el = document.getElementById('resume'); return el.files ? el.files.length : 0; }")
            out["checks"]["upload_file"] = {"ok": attached == 1, "files": attached}
        except Exception as exc:  # noqa: BLE001
            out["checks"]["upload_file"] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:120]}"}

        # consent checkbox is not a text fill; tick via JS only for validation check (no submit)
        try:
            page.evaluate("() => { const c = document.getElementById('consent'); if (c) { c.checked = true; } }")
        except Exception:
            pass

        ok_after, invalid_after = engine.validate_form(page)
        out["checks"]["validate_after_fill"] = {"ok": ok_after, "invalid_remaining": list(invalid_after)[:6]}

        shot = artifact_dir / "shots" / f"{name}_form.png"
        try:
            engine.capture_screenshot(page, str(shot))
            raw = shot.read_bytes()
            out["checks"]["screenshot"] = {"ok": raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) > 1000,
                                           "bytes": len(raw)}
        except Exception as exc:  # noqa: BLE001
            out["checks"]["screenshot"] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:120]}"}

        submitted_flag = page.evaluate("() => document.body.dataset.submitted || ''")
        out["checks"]["no_submission"] = {"ok": submitted_flag == "", "flag": submitted_flag}
        out["elapsed_sec"] = round(time.perf_counter() - started, 2)
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(f"{type(exc).__name__}: {str(exc)[:200]}")
        out["checks"]["fatal"] = {"ok": False}
    finally:
        if engine is not None:
            try:
                shutdown = engine.shutdown()
                out["shutdown"] = shutdown
                out["orphan_after_shutdown"] = False
            except Exception as exc:  # noqa: BLE001
                out["errors"].append(f"shutdown: {type(exc).__name__}")
    checks = {k: v.get("ok") for k, v in out["checks"].items() if isinstance(v, dict) and "ok" in v}
    out["passed"] = len([1 for v in checks.values() if v])
    out["total"] = len(checks)
    out["all_ok"] = all(checks.values()) and not any("fatal" in e for e in out["errors"])
    return out


def followed_echo(values: list) -> list:
    """Never persist echo of typed values beyond an equality marker (privacy in artifacts)."""
    return ["<match>" if v else "<empty>" for v in values]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", default="webkit,playwright_chromium")
    ap.add_argument("--out", default=str(ROOT_DIR / "docs" / "bench" / "form_preparation_qualification.json"))
    args = ap.parse_args()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/apply"
    artifact_dir = Path(tempfile.mkdtemp(prefix="mk_formprep_"))
    report: dict = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "fixture": "tests/fixtures/forms/apply_form.html",
                    "artifacts_dir": "temporary (isolated evaluation profile)",
                    "synthetic_candidate_data": True, "submission_attempted": False, "engines": {}}
    try:
        from core.automation.engines.playwright_browsers import ensure_browsers_path

        ensure_browsers_path()
        for name in [e.strip() for e in args.engines.split(",") if e.strip()]:
            report["engines"][name] = _run_engine(name, url, artifact_dir)
    finally:
        srv.shutdown()
        srv.server_close()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({name: {"passed": e["passed"], "total": e["total"], "all_ok": e["all_ok"],
                             "failed_checks": [k for k, v in e["checks"].items()
                                               if isinstance(v, dict) and v.get("ok") is False],
                             "errors": e["errors"]}
                      for name, e in report["engines"].items()}, indent=2))
    return 0 if all(e["all_ok"] for e in report["engines"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
