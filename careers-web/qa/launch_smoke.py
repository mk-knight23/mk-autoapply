"""Run after npm run build. Uses an ephemeral loopback fixture with no email provider."""
import json
from pathlib import Path
import re
import subprocess

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent


def smoke(page, site, token):
    page.set_default_timeout(4500)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(site + "/") else r.abort())
    routes = re.findall(r"  '(/[^']*)':", (ROOT / "src/App.jsx").read_text())
    for path in routes + ["/old-path"]:
        assert page.goto(site + path).ok
        page.locator("main h1").first.wait_for()
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), path
    print(f"{len(routes)} routes plus fallback passed at 1440px and 390px")
    page.goto(site + "/registration-success?ref=MK-C-ABCDEF")
    page.get_by_text("Open this page", exact=False).wait_for()
    assert not page.locator(".success__ref").count()

    page.goto(site + "/contact")
    page.fill("#c-name", "Test Person")
    page.fill("#c-email", "person@example.org")
    page.fill("#c-msg", "Do you review cover letters?")
    page.locator("form button").click()
    page.get_by_text("Message received").wait_for()
    page.goto(site + "/apply")
    for key, value in dict(fullName="Test Person", email="person@example.org",
                           phone="+91 90000 00000", city="Pune", country="India").items():
        page.fill("#f-" + key, value)
    page.get_by_role("button", name="Continue").first.click()
    page.select_option("#f-employmentStatus", "Employed, open to opportunities")
    page.fill("#f-yearsExperience", "5")
    page.fill("#f-currentRole", "Software Engineer")
    page.fill("#f-desiredRoles", "Backend Engineer")
    page.get_by_label("Remote", exact=True).check()
    page.get_by_role("button", name="Continue").first.click()
    page.set_input_files("#f-resumeFile", {"name": "test.pdf", "mimeType": "application/pdf",
                                          "buffer": b"%PDF-1.4\nfixture\n%%EOF\n"})
    page.fill("#f-linkedin", "https://www.linkedin.com/in/qa-demo")
    page.get_by_role("button", name="Review").first.click()
    page.check("#f-consent")
    # A saved registration must show its reference even if the follow-up read fails.
    page.route(site + "/api/intake?action=status", lambda r: r.fulfill(status=503), times=1)
    page.get_by_role("button", name="Submit registration").click()
    page.wait_for_url(site + "/registration-success")
    reference = page.locator(".success__ref b").inner_text()
    page.get_by_text("Private status is unavailable", exact=False).first.wait_for()
    page.goto(site + "/dashboard")
    assert page.locator(".success__ref b").inner_text() == reference
    page.goto(site + "/ops")
    page.fill("#ops-token", token)
    page.get_by_role("button", name="Sign in").click()
    page.get_by_text(reference).first.wait_for()
    page.locator("summary").first.click()
    page.get_by_text("Do you review cover letters?").wait_for()
    page.get_by_role("button", name="Sign out").click()
    page.locator("#ops-token").wait_for()
    assert not page.get_by_text(reference).count()
    assert not errors, errors
    print("Blocked forged receipt, contact saved, registered, verified status, operator read both and signed out")


if __name__ == "__main__":
    with subprocess.Popen(["node", "qa/launch_fixture.mjs"], cwd=ROOT,
                          stdout=subprocess.PIPE, text=True) as fixture:
        try:
            config = json.loads(fixture.stdout.readline())
            with sync_playwright() as p:
                browser = p.chromium.launch()
                smoke(browser.new_page(), **config)
                browser.close()
        finally:
            fixture.terminate()
