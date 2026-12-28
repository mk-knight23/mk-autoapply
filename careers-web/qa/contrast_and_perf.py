#!/usr/bin/env python3
"""Contrast audit (WCAG 2.2) for the Careers golden palette + production perf measurement."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

OUT = Path.home() / "Downloads" / "MK-Hermes" / "Golden-Careers-Showcase"
OUT.mkdir(parents=True, exist_ok=True)

TOKENS = {
    "ivory": "#FFFCF5", "pearl": "#FFFFFF", "warm": "#F8F6F0", "warm2": "#F2EDE1",
    "ink": "#20201E", "ink2": "#65635E", "ink3": "#857F72",
    "gold": "#D4AF37", "goldink": "#896519", "bronze": "#684A12", "champagne": "#F4E7BE",
    "success": "#167653", "success_bg": "#E7F4EE", "warning": "#93620B", "warning_bg": "#FBF1DC",
    "error": "#A33446", "error_bg": "#FBEBEE", "info": "#2E5A88", "info_bg": "#EAF1F9",
}

PAIRS = [
    ("ink", "ivory", "body text on page", 4.5),
    ("ink2", "ivory", "secondary text on page", 4.5),
    ("ink2", "warm", "secondary text on warm band", 4.5),
    ("ink2", "pearl", "secondary text on card", 4.5),
    ("goldink", "ivory", "eyebrow / link gold text", 4.5),
    ("bronze", "ivory", "display italic accent", 3.0),
    ("ink", "gold", "primary button label", 4.5),
    ("ink", "champagne", "chip text on champagne", 4.5),
    ("success", "success_bg", "success badge", 4.5),
    ("warning", "warning_bg", "warning badge", 4.5),
    ("error", "error_bg", "error badge / summary", 4.5),
    ("info", "info_bg", "info badge", 4.5),
    ("gold", "ivory", "brand gold as TEXT (must fail → decorative only)", 4.5),
    ("ink3", "ivory", "tertiary decorative text (expected below AA)", 4.5),
]


def lum(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    def f(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def ratio(fg: str, bg: str) -> float:
    a, b = lum(fg), lum(bg)
    hi, lo = max(a, b), min(a, b)
    return round((hi + 0.05) / (lo + 0.05), 2)


results = []
for fg, bg, use, need in PAIRS:
    r = ratio(TOKENS[fg], TOKENS[bg])
    results.append({"foreground": f"{fg} {TOKENS[fg]}", "background": f"{bg} {TOKENS[bg]}", "use": use,
                    "ratio": r, "wcag_aa_required": need, "pass": r >= need})
(OUT / "accessibility-contrast.json").write_text(json.dumps({
    "standard": "WCAG 2.2 AA contrast (relative luminance ratio)",
    "method": "computed from design tokens (sRGB) — not a browser axe/Pa11y scan",
    "pairs": results,
    "failures_requiring_action": [x for x in results if not x["pass"] and "expected" not in x["use"]],
}, indent=2), encoding="utf-8")
print(json.dumps([{ "use": r["use"], "ratio": r["ratio"], "pass": r["pass"]} for r in results], indent=1))

# ---- production perf (lab, local preview server, headless Chromium, no throttling)
if "--perf" in sys.argv:
    from playwright.sync_api import sync_playwright

    JS = """() => new Promise((resolve) => {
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
                 ttfb_ms: Math.round(nav.responseStart || 0), dcl_ms: Math.round(nav.domContentLoadedEventEnd || 0),
                 load_ms: Math.round(nav.loadEventEnd || 0), transferred_kb: Math.round(bytes / 1024),
                 requests: res.length});
      }, 2000);
    })"""
    perf = {"url": "http://127.0.0.1:8801/", "build": "production (vite build)", "throttling": "none (desktop headless, local server)"}
    with sync_playwright() as p:
        cache = Path.home() / ".mk-autoapply-eval" / "browsers"
        exe = None
        for pat in ("chromium-*/chrome-mac-*/Chromium.app/Contents/MacOS/Chromium", "chromium_headless_shell-*/chrome-headless-shell-mac-*/chrome-headless-shell"):
            hits = sorted(cache.glob(pat))
            if hits:
                exe = str(hits[-1]); break
        try:
            browser = p.chromium.launch(headless=True)
        except Exception:
            browser = p.chromium.launch(executable_path=exe, headless=True)
        for label, vp in (("desktop_1440", {"width": 1440, "height": 1000}), ("mobile_390", {"width": 390, "height": 844})):
            ctx = browser.new_context(viewport=vp)
            page = ctx.new_page()
            page.goto(perf["url"], wait_until="load")
            perf[label] = page.evaluate(JS)
            ctx.close()
        browser.close()
    (OUT / "performance-lab.json").write_text(json.dumps(perf, indent=2), encoding="utf-8")
    print(json.dumps(perf, indent=1))
