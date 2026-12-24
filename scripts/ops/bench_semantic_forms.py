"""Phase A/B observation run for semantic forms + verification ledger inputs (synthetic fixture).

Phase A — deterministic classifier only (runtime default flags OFF): capture the form snapshot
          from a synthetic fixture in an isolated Playwright Chromium, classify every visible
          control, compare with the expected canonical keys.
Phase B — semantic-forms flag ON in observation mode (``MK_SEMANTIC_FORMS=1``): capture the
          same form through ``core.forms.integration.capture`` + ``audit_snapshot`` and compare
          classifications with Phase A; measure capture/classification overhead.

No candidate data, no network except the local fixture server, no submissions, no model calls.
Writes ``docs/bench/semantic_forms_phase_ab.json``.
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

FIXTURE_HTML = """<!doctype html>
<html><head><title>Synthetic ATS form</title></head><body><form id="application-form">
  <label>Full name <input name="full_name" autocomplete="name" required></label>
  <label>Email address <input name="email" type="email" required></label>
  <label>Phone number <input name="phone" type="tel" required></label>
  <label>LinkedIn profile <input name="linkedin" type="url"></label>
  <label>Portfolio or personal website <input name="website" type="url"></label>
  <label>Country <select name="country" autocomplete="country"><option>India</option><option>Other</option></select></label>
  <label>Are you legally authorized to work in this country?
    <select name="work_auth" required><option>Yes</option><option>No</option></select></label>
  <label>Will you require visa sponsorship?
    <select name="sponsorship" required><option>No</option><option>Yes</option></select></label>
  <label>What is your notice period? <input name="notice" required></label>
  <label>Expected salary <input name="salary"></label>
  <label>Upload your resume <input name="resume" type="file" required></label>
  <label>GitHub URL <input name="github" type="url"></label>
  <label><input type="checkbox" name="consent" required> I consent to the privacy policy</label>
  <label>How did you hear about us? <select name="source"><option>Job board</option><option>Referral</option></select></label>
  <label>Cover letter <textarea name="cover_letter"></textarea></label>
  <label>Preferred pronouns (optional) <input name="pronouns"></label>
  <button type="submit">Submit application</button>
</form></body></html>"""

# expected canonical key per control name
EXPECTED = {
    "full_name": "full_name",
    "email": "email",
    "phone": "phone",
    "linkedin": "linkedin",
    "website": "portfolio",
    "country": "country",
    "work_auth": "work_authorization",
    "sponsorship": "sponsorship",
    "notice": "notice_period",
    "salary": "salary",
    "resume": "resume",
    "github": "github",
    "consent": "consent",
    "source": "custom_question",
    "cover_letter": "custom_question",
    "pronouns": "custom_question",
}


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = FIXTURE_HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


def _rows_by_name(rows: list[dict], snapshot) -> dict[str, dict]:
    """Map classification rows back to control ``name`` via the snapshot element order."""
    els = [el for el in getattr(snapshot, "elements", []) if getattr(el, "visible", True)
           and getattr(el, "enabled", True)
           and str(getattr(el, "role", "")).lower() not in {"button", "link"}
           and str(getattr(el, "field_type", "")).lower() != "hidden"]
    out: dict[str, dict] = {}
    for el, row in zip(els, rows):
        key = str(getattr(el, "name_attr", "") or getattr(el, "html_id", "") or getattr(el, "name", "") or row.get("ref"))
        out[key] = row
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT_DIR / "docs" / "bench" / "semantic_forms_phase_ab.json"))
    args = ap.parse_args()

    from core.forms.classifier import classify_snapshot
    from core.forms.integration import audit_snapshot, capture
    from core.forms.snapshot import snapshot_page

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/apply"

    profile = Path(tempfile.mkdtemp(prefix="mk_sem_forms_"))
    result: dict = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "fixture": url.split("?")[0],
                    "model_spend": {"usd": 0.0}, "candidate_data": False}
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch_persistent_context(user_data_dir=str(profile), headless=True)
            try:
                page = browser.new_page()
                page.goto(url, wait_until="domcontentloaded")

                # Phase A: deterministic snapshot + classifier, flags OFF
                os.environ.pop("MK_SEMANTIC_FORMS", None)
                os.environ.pop("MK_SEMANTIC_FILL", None)
                t0 = time.perf_counter()
                snap_a = snapshot_page(page)
                t_snap = (time.perf_counter() - t0) * 1000.0
                t1 = time.perf_counter()
                rows_a = classify_snapshot(snap_a)
                t_cls = (time.perf_counter() - t1) * 1000.0
                by_name_a = _rows_by_name(rows_a, snap_a)

                correct = unresolved = wrong = 0
                per_field = {}
                sensitive = 0
                required_missed = 0
                for name, expected in EXPECTED.items():
                    row = by_name_a.get(name)
                    if not row:
                        per_field[name] = {"expected": expected, "actual": None, "verdict": "missing_from_snapshot"}
                        wrong += 1
                        continue
                    actual = row["canonical_key"]
                    verdict = ("correct" if actual == expected
                               else "unresolved" if actual == "custom_question" or row.get("needs_review")
                               else "wrong")
                    if verdict == "correct":
                        correct += 1
                    elif verdict == "unresolved":
                        unresolved += 1
                    else:
                        wrong += 1
                    if row.get("sensitive"):
                        sensitive += 1
                    if row.get("required") and verdict != "correct":
                        required_missed += 1
                    per_field[name] = {"expected": expected, "actual": actual, "verdict": verdict,
                                       "confidence": row.get("confidence"), "reason": row.get("reason"),
                                       "needs_review": row.get("needs_review"), "sensitive": row.get("sensitive")}

                # Phase B: semantic-forms flag ON in observation-only mode
                os.environ["MK_SEMANTIC_FORMS"] = "1"
                t2 = time.perf_counter()
                tracker, snap_b = capture(page)
                t_capture = (time.perf_counter() - t2) * 1000.0
                audit = audit_snapshot(snap_b) if snap_b is not None else {"error": "no_snapshot"}
                rows_b = classify_snapshot(snap_b) if snap_b is not None else []
                by_name_b = _rows_by_name(rows_b, snap_b) if snap_b is not None else {}
                same = all(
                    (by_name_a.get(n) or {}).get("canonical_key") == (by_name_b.get(n) or {}).get("canonical_key")
                    for n in EXPECTED
                )
                os.environ.pop("MK_SEMANTIC_FORMS", None)

                total = len(EXPECTED)
                result.update({
                    "phase_a_deterministic": {
                        "fields_expected": total,
                        "fields_snapshotted": len(rows_a),
                        "correct": correct,
                        "unresolved_needs_review": unresolved,
                        "wrong": wrong,
                        "sensitive_flagged": sensitive,
                        "required_fields_not_classified": required_missed,
                        "accuracy_pct": round(100.0 * correct / total, 1),
                        "snapshot_ms": round(t_snap, 1),
                        "classify_ms": round(t_cls, 1),
                        "per_field": per_field,
                    },
                    "phase_b_semantic_forms_observation": {
                        "flag": "MK_SEMANTIC_FORMS=1",
                        "capture_available": snap_b is not None,
                        "capture_ms": round(t_capture, 1),
                        "tracker_available": tracker is not None,
                        "audit": audit,
                        "classification_identical_to_phase_a": same,
                        "fields_classified": len(rows_b),
                        "overhead_ms": round(max(0.0, t_capture - (t_snap + t_cls)), 1),
                    },
                    "flags_default_state": {
                        "MK_SEMANTIC_FORMS": "off (default)",
                        "MK_SEMANTIC_FILL": "off (default)",
                        "MK_VERIFICATION_LEDGER": "off (default)",
                    },
                    "recommendation": (
                        "Classifer is deterministic and safe to use for observation; semantic fill and the "
                        "verification ledger should stay default-off until a live synthetic submission run "
                        "with evidence comparison is approved. No live flag change is proposed by this run."
                    ),
                })
            finally:
                browser.close()
    finally:
        srv.shutdown()
        srv.server_close()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    a = result.get("phase_a_deterministic") or {}
    b = result.get("phase_b_semantic_forms_observation") or {}
    print(json.dumps({"out": str(out_path), "accuracy_pct": a.get("accuracy_pct"),
                      "correct": a.get("correct"), "unresolved": a.get("unresolved_needs_review"),
                      "wrong": a.get("wrong"), "snapshot_ms": a.get("snapshot_ms"),
                      "capture_ms": b.get("capture_ms"),
                      "identical": b.get("classification_identical_to_phase_a")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
