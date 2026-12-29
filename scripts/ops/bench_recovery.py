"""Local synthetic benchmark. Uses fresh headless contexts and no candidate state."""
import json
import time

import psutil
from playwright.sync_api import sync_playwright

HTML = """<main><h1>Fixture job</h1></main><script>
setTimeout(()=>document.querySelector('main').innerHTML += '<input id="name">', 60)
</script>"""


def measure(pw, channel):
    proc = psutil.Process()
    drivers = set(proc.children())
    start = time.monotonic()
    browser = pw.chromium.launch(channel=channel)
    launched = time.monotonic()
    rss = []
    cpu = {}
    tracked = set()

    def sample():
        total = 0
        for child in set(proc.children(recursive=True)) - drivers:
            with child.oneshot():
                try:
                    total += child.memory_info().rss
                    clock = child.cpu_times()
                    cpu[child.pid] = clock.user + clock.system
                    tracked.add(child)
                except psutil.NoSuchProcess:
                    continue
        rss.append(total / 2**20)

    pages = []
    try:
        for index in range(4):
            context = browser.new_context(offline=True)
            page = context.new_page()
            page.set_default_timeout(5000)
            pages.append(page)
            sample()
        nav = time.monotonic()
        for page in pages:
            page.set_content(HTML)
        loaded = time.monotonic()
        for page in pages:
            page.locator("#name").wait_for()
        ready = time.monotonic()
        for index, page in enumerate(pages):
            page.fill("#name", str(index))
            sample()
        extracting = time.monotonic()
        for index, page in enumerate(pages):
            assert page.input_value("#name") == str(index)
            assert page.inner_text("h1") == "Fixture job"
        done = time.monotonic()
        sample()
        # Close one fixture tab abruptly, then rebuild it without resubmitting anything.
        pages[0].close()
        replacement = browser.contexts[0].new_page()
        replacement.set_content(HTML)
        replacement.locator("#name").wait_for(timeout=5000)
        assert pages[3].input_value("#name") == "3"
        restored = time.monotonic()
    finally:
        browser.close()
    closed = time.monotonic()
    time.sleep(0.3)
    return dict(channel=channel or "chromium", contexts=4, startup_s=launched-start,
                navigation_s=loaded-nav, ready_s=ready-nav, extraction_s=done-extracting,
                sampled_peak_tree_mib=max(rss), last_tree_mib=rss[-1],
                tree_cpu_pct_single_core=sum(cpu.values())/(done-start)*100,
                replace_closed_tab_s=restored-done, close_s=closed-restored,
                surviving_children=sum(p.is_running() for p in tracked))


if __name__ == "__main__":
    for engine in ("chrome", None):
        with sync_playwright() as playwright:
            # Exclude the Playwright driver from browser cleanup accounting.
            result = measure(playwright, engine)
        print(json.dumps(result))
