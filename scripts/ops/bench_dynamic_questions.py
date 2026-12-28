"""Dynamic-question qualification harness (synthetic conditional form, no submission).

Opens ``tests/fixtures/forms/dynamic_questions.html`` in a qualified Playwright browser engine
and verifies that conditional questions behave like live ATS forms:

    hidden before trigger → revealed + required after selecting the trigger option →
    second-level reveal (select "Other" → free-text field) → conditional fields are fillable
    → validate_form reflects the newly required fields → no submission occurs.

    .venv/bin/python scripts/ops/bench_dynamic_questions.py --engines webkit,playwright_chromium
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

FIXTURE = ROOT_DIR / "tests" / "fixtures" / "forms" / "dynamic_questions.html"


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


def _visible_field_ids(engine, page) -> list[str]:
    form = engine.inspect_form(page)
    return sorted(str(f.get("id") or f.get("name") or "") for f in (form.get("fields") or []) if f.get("visible"))


def _required_ids(engine, page) -> list[str]:
    form = engine.inspect_form(page)
    return sorted(str(f.get("id") or f.get("name") or "") for f in (form.get("fields") or []) if f.get("required") and f.get("visible"))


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
        page.wait_for_timeout(300)

        before = _visible_field_ids(engine, page)
        out["checks"]["conditional_hidden_initially"] = {
            "ok": not ({"visa_type", "visa_other", "relocate_city", "source_other"} & set(before)),
            "visible": before,
        }
        ok0, invalid0 = engine.validate_form(page)
        out["checks"]["validate_initial"] = {"ok": (not ok0) and len(invalid0) >= 2, "invalid": len(invalid0)}

        # trigger 1: visa sponsorship = yes -> reveals visa_type select
        engine.select_option(page, "#need_sponsorship", "yes")
        page.wait_for_timeout(150)
        after_yes = _visible_field_ids(engine, page)
        req_yes = _required_ids(engine, page)
        out["checks"]["reveals_visa_type"] = {
            "ok": "visa_type" in after_yes and "visa_type" in req_yes,
            "new_fields": sorted(set(after_yes) - set(before)),
        }

        # trigger 2: visa_type = other -> reveals free-text visa_other (second-level conditional)
        engine.select_option(page, "#visa_type", "other")
        page.wait_for_timeout(150)
        after_other = _visible_field_ids(engine, page)
        out["checks"]["second_level_reveal"] = {
            "ok": "visa_other" in after_other,
            "visible": after_other,
        }

        # trigger 3: relocation = yes -> reveals required relocate_city
        try:
            page.check("#relocate_yes")
        except Exception:
            page.evaluate("() => { const el = document.getElementById('relocate_yes'); el.checked = true; el.dispatchEvent(new Event('change', {bubbles: true})); }")
        page.wait_for_timeout(150)
        req_rel = _required_ids(engine, page)
        out["checks"]["reveals_relocate_city"] = {"ok": "relocate_city" in req_rel}

        # trigger 4: source = other -> reveals source_other
        engine.select_option(page, "#source", "other")
        page.wait_for_timeout(150)
        after_src = _visible_field_ids(engine, page)
        out["checks"]["reveals_source_other"] = {"ok": "source_other" in after_src}

        # fill conditional fields with synthetic values and re-validate
        filled = True
        for sel, val in (("#full_name", "Test Candidate"), ("#visa_other", "Synthetic visa note"),
                         ("#relocate_city", "Test City"), ("#source_other", "Synthetic source")):
            try:
                engine.fill_field(page, sel, val)
            except Exception as exc:  # noqa: BLE001
                filled = False
                out["errors"].append(f"{sel}: {type(exc).__name__}: {str(exc)[:100]}")
        try:
            page.evaluate("() => { const c = document.getElementById('consent'); if (c) c.checked = true; }")
        except Exception:
            pass
        out["checks"]["fill_conditional_fields"] = {"ok": filled, "filled": 4}

        ok1, invalid1 = engine.validate_form(page)
        out["checks"]["validate_after_conditional_fill"] = {"ok": ok1, "invalid_remaining": list(invalid1)[:6]}

        state = page.evaluate("() => window.__DYNAMIC_STATE__ || null")
        out["checks"]["dynamic_state_flags"] = {
            "ok": isinstance(state, dict) and bool(state.get("sponsorship")) and bool(state.get("relocation"))
            and bool(state.get("source_other")) and bool(state.get("visa_other")),
            "state": state,
        }

        shot = artifact_dir / "shots" / f"{name}_dynamic.png"
        try:
            engine.capture_screenshot(page, str(shot))
            out["checks"]["screenshot"] = {"ok": shot.stat().st_size > 1000, "bytes": shot.stat().st_size}
        except Exception as exc:  # noqa: BLE001
            out["checks"]["screenshot"] = {"ok": False, "error": type(exc).__name__}

        submitted = page.evaluate("() => document.body.dataset.submitted || ''")
        out["checks"]["no_submission"] = {"ok": submitted == "", "flag": submitted}
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(f"{type(exc).__name__}: {str(exc)[:200]}")
    finally:
        if engine is not None:
            try:
                out["shutdown"] = engine.shutdown()
            except Exception as exc:  # noqa: BLE001
                out["errors"].append(f"teardown: {type(exc).__name__}")
    checks = {k: v.get("ok") for k, v in out["checks"].items() if isinstance(v, dict) and "ok" in v}
    out["passed"] = len([1 for v in checks.values() if v])
    out["total"] = len(checks)
    out["all_ok"] = all(checks.values()) and not out["errors"]
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", default="webkit,playwright_chromium")
    ap.add_argument("--out", default=str(ROOT_DIR / "docs" / "bench" / "dynamic_questions_qualification.json"))
    args = ap.parse_args()

    from core.automation.engines.playwright_browsers import ensure_browsers_path

    ensure_browsers_path()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/apply"
    artifact_dir = Path(tempfile.mkdtemp(prefix="mk_dynq_"))
    report: dict = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "fixture": "tests/fixtures/forms/dynamic_questions.html",
        "synthetic_candidate_data": True,
        "submission_attempted": False,
        "engines": {},
    }
    try:
        for name in [e.strip() for e in args.engines.split(",") if e.strip()]:
            report["engines"][name] = _run_engine(name, url, artifact_dir)
    finally:
        srv.shutdown()
        srv.server_close()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({name: {"passed": e["passed"], "total": e["total"], "all_ok": e["all_ok"],
                             "failed": [k for k, v in e["checks"].items() if isinstance(v, dict) and v.get("ok") is False],
                             "errors": e["errors"]}
                      for name, e in report["engines"].items()}, indent=2))
    return 0 if all(e["all_ok"] for e in report["engines"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
