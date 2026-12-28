#!/usr/bin/env python3
"""Visual + behavioural QA for the MK Careers website (local Playwright, lab measurements).

Run (from the repo root, with the site on :8800 and intake on :8795):
    PLAYWRIGHT_BROWSERS_PATH=$HOME/.mk-autoapply-eval/browsers \
      .venv/bin/python careers-web/qa/visual_qa.py --site http://127.0.0.1:8800 \
      --out ~/Downloads/MK-Hermes/Golden-Careers-Showcase

Produces screenshots (desktop / mobile / states), a JSON report with console errors,
horizontal-overflow checks, lab LCP/CLS for the homepage, and the registration E2E result.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import zipfile
from pathlib import Path

ROUTES = [
    ("home", "/"),
    ("how-it-works", "/how-it-works"),
    ("services", "/services"),
    ("about", "/about"),
    ("faq", "/faq"),
    ("privacy", "/privacy"),
    ("terms", "/terms"),
    ("contact", "/contact"),
    ("apply", "/apply"),
    ("candidate-preview", "/candidate-preview"),
    ("admin-preview", "/admin-preview"),
    ("registration-success", "/registration-success?ref=MK-C-DEMO01"),
]

DESKTOP = (1440, 1000)
MOBILE = (390, 844)


def make_docx(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>Demo Candidate</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>AI Engineer - 5 years experience - Python, TypeScript, LLM tooling</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>demo.candidate@example.com | Pune, India</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships>'
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", body)
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="http://127.0.0.1:8800")
    ap.add_argument("--out", default=str(Path.home() / "Downloads" / "MK-Hermes" / "Golden-Careers-Showcase"))
    ap.add_argument("--skip-flow", action="store_true")
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    out = Path(args.out).expanduser()
    shots = out / "screenshots"
    (shots / "desktop").mkdir(parents=True, exist_ok=True)
    (shots / "mobile").mkdir(parents=True, exist_ok=True)
    (shots / "states").mkdir(parents=True, exist_ok=True)

    report: dict = {"site": args.site, "generated": time.strftime("%Y-%m-%dT%H:%M:%S"), "routes": {}, "flow": {}, "console_errors": [], "page_errors": []}

    LCP_JS = """() => new Promise((resolve) => {
      let lcp = 0, cls = 0;
      try {
        new PerformanceObserver((l) => { for (const e of l.getEntries()) lcp = Math.max(lcp, e.startTime); }).observe({type: 'largest-contentful-paint', buffered: true});
        new PerformanceObserver((l) => { for (const e of l.getEntries()) { if (!e.hadRecentInput) cls += e.value; } }).observe({type: 'layout-shift', buffered: true});
      } catch (e) {}
      setTimeout(() => {
        const nav = performance.getEntriesByType('navigation')[0] || {};
        const res = performance.getEntriesByType('resource');
        const bytes = res.reduce((n, r) => n + (r.transferSize || 0), 0) + (nav.transferSize || 0);
        resolve({lcp_ms: Math.round(lcp), cls: Math.round(cls * 1000) / 1000,
                 domContentLoaded: Math.round(nav.domContentLoadedEventEnd || 0),
                 loadEvent: Math.round(nav.loadEventEnd || 0),
                 transferred_kb: Math.round(bytes / 1024), requests: res.length});
      }, 1800);
    })"""

    OVERFLOW_JS = """() => {
      const doc = document.documentElement;
      const offenders = [];
      if (doc.scrollWidth > window.innerWidth + 1) {
        for (const el of document.querySelectorAll('body *')) {
          const r = el.getBoundingClientRect();
          if (r.right > window.innerWidth + 1 && r.width > 0) {
            offenders.push((el.tagName.toLowerCase()) + (el.className && typeof el.className === 'string' ? '.' + el.className.split(' ')[0] : '') + ':' + Math.round(r.right));
            if (offenders.length >= 6) break;
          }
        }
      }
      return {overflow: doc.scrollWidth > window.innerWidth + 1, scrollWidth: doc.scrollWidth, innerWidth: window.innerWidth, offenders};
    }"""

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception:
            cache = Path.home() / ".mk-autoapply-eval" / "browsers"
            exe = None
            for pat in ("chromium-*/chrome-mac-*/Chromium.app/Contents/MacOS/Chromium",
                        "chromium_headless_shell-*/chrome-headless-shell-mac-*/chrome-headless-shell"):
                hits = sorted(cache.glob(pat))
                if hits:
                    exe = str(hits[-1])
                    break
            browser = p.chromium.launch(executable_path=exe, headless=True)

        ctx = browser.new_context(viewport={"width": DESKTOP[0], "height": DESKTOP[1]}, device_scale_factor=1)
        page = ctx.new_page()
        page.on("console", lambda m: report["console_errors"].append(f"{m.type}: {m.text}"[:300]) if m.type == "error" else None)
        page.on("pageerror", lambda e: report["page_errors"].append(str(e)[:300]))

        # --- route sweep at desktop + mobile
        for name, path in ROUTES:
            entry = {"path": path}
            for label, (w, h) in (("desktop", DESKTOP), ("mobile", MOBILE)):
                page.set_viewport_size({"width": w, "height": h})
                page.goto(args.site + path, wait_until="networkidle", timeout=30000)
                page.wait_for_timeout(350)
                info = page.evaluate(OVERFLOW_JS)
                heights = page.evaluate("() => ({doc: document.documentElement.scrollHeight})")
                target = shots / label / f"{name}-{w}.png"
                page.screenshot(path=str(target), full_page=True)
                entry[label] = {"overflow": info, "height": heights["doc"], "title": page.title(), "screenshot": str(target)}
            report["routes"][name] = entry

        # --- lab performance on the homepage (desktop + mobile)
        perf = {}
        for label, (w, h) in (("desktop", DESKTOP), ("mobile", MOBILE)):
            page.set_viewport_size({"width": w, "height": h})
            page.goto(args.site + "/", wait_until="load", timeout=30000)
            perf[label] = page.evaluate(LCP_JS)
        report["performance_lab"] = perf

        # --- keyboard focus visibility check on home
        page.set_viewport_size({"width": DESKTOP[0], "height": DESKTOP[1]})
        page.goto(args.site + "/", wait_until="networkidle")
        page.keyboard.press("Tab")
        report["first_focus"] = page.evaluate("() => { const e = document.activeElement; const s = getComputedStyle(e); return {tag: e.tagName, text: (e.innerText||'').slice(0,40), boxShadow: s.boxShadow}; }")

        # --- registration flow E2E (creates a real record in the local preview intake store)
        if not args.skip_flow:
            flow = {}
            page.set_viewport_size({"width": DESKTOP[0], "height": DESKTOP[1]})
            page.goto(args.site + "/apply", wait_until="networkidle")
            # empty submit → error summary
            page.get_by_role("button", name="Continue").first.click()
            page.wait_for_timeout(300)
            flow["error_summary_visible"] = page.locator(".error-summary").is_visible()
            flow["error_keys"] = page.evaluate("() => Array.from(document.querySelectorAll('.error-summary a')).map(a => a.innerText.slice(0, 60))")
            page.screenshot(path=str(shots / "states" / "apply-validation-errors.png"), full_page=True)

            # mobile error state
            page.set_viewport_size({"width": MOBILE[0], "height": MOBILE[1]})
            page.wait_for_timeout(200)
            page.screenshot(path=str(shots / "states" / "apply-validation-errors-mobile.png"), full_page=True)
            page.set_viewport_size({"width": DESKTOP[0], "height": DESKTOP[1]})

            # step 1
            stamp = str(int(time.time()))
            email = f"qa.demo+{stamp}@example.com"
            page.fill("#f-fullName", "QA Demo Candidate")
            page.fill("#f-email", email)
            page.fill("#f-phone", "+91 90000 00000")
            page.fill("#f-city", "Pune")
            page.fill("#f-country", "India")
            page.screenshot(path=str(shots / "states" / "apply-step1-filled.png"), full_page=True)
            page.get_by_role("button", name="Continue").first.click()
            page.wait_for_timeout(250)

            # step 2
            page.select_option("#f-employmentStatus", "Employed, open to opportunities")
            page.fill("#f-yearsExperience", "5")
            page.fill("#f-currentRole", "Software Engineer")
            page.fill("#f-desiredRoles", "AI Engineer, Backend Engineer")
            page.get_by_label("Remote", exact=True).check()
            page.screenshot(path=str(shots / "states" / "apply-step2-filled.png"), full_page=True)
            page.get_by_role("button", name="Continue").first.click()
            page.wait_for_timeout(250)

            # step 3: upload a synthetic docx
            docx = make_docx(Path(__file__).resolve().parent / "fixtures" / "demo_resume.docx")
            page.set_input_files("#f-resumeFile", str(docx))
            page.fill("#f-linkedin", "https://www.linkedin.com/in/qa-demo")
            page.wait_for_timeout(200)
            flow["resume_selected"] = "demo_resume.docx" in page.inner_text(".upload")
            page.screenshot(path=str(shots / "states" / "apply-step3-resume.png"), full_page=True)
            page.get_by_role("button", name="Review").first.click()
            page.wait_for_timeout(250)

            # step 4: review + consent
            page.screenshot(path=str(shots / "states" / "apply-step4-review.png"), full_page=True)
            page.check("#f-consent")
            page.get_by_role("button", name="Submit registration").click()
            try:
                page.wait_for_url("**/registration-success**", timeout=20000)
                flow["success_url"] = page.url
                flow["reference"] = page.evaluate("() => new URLSearchParams(location.search).get('ref')")
                page.wait_for_timeout(400)
                page.screenshot(path=str(shots / "states" / "registration-success.png"), full_page=True)
                page.set_viewport_size({"width": MOBILE[0], "height": MOBILE[1]})
                page.wait_for_timeout(250)
                page.screenshot(path=str(shots / "states" / "registration-success-mobile.png"), full_page=True)
            except Exception as exc:  # noqa: BLE001
                flow["error"] = f"did not reach success page: {exc}"
                page.screenshot(path=str(shots / "states" / "registration-failure.png"), full_page=True)
            report["flow"] = flow

        browser.close()

    (out / "qa-results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    overflows = [f"{k}:{lbl}" for k, v in report["routes"].items() for lbl in ("desktop", "mobile") if v[lbl]["overflow"]["overflow"]]
    print(json.dumps({
        "routes": len(report["routes"]),
        "overflows": overflows,
        "console_errors": report["console_errors"][:5],
        "page_errors": report["page_errors"][:5],
        "performance_lab": report.get("performance_lab"),
        "flow": report.get("flow"),
        "first_focus": report.get("first_focus"),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
