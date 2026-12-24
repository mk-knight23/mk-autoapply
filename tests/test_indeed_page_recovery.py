"""Indeed page-loss handling: closed-tab simulation after item six, checkpoints."""

import tempfile
import unittest
from pathlib import Path

from core.common import page_recovery
from core.common.page_recovery import (
    PageCheckpoint,
    classify_item_exception,
    is_closed_error,
    page_loss_kind,
)

ROOT = Path(__file__).resolve().parents[1]
INDEED_DRIVER = (ROOT / "core" / "platforms" / "indeed" / "driver.py").read_text(encoding="utf-8")


class FakeContext:
    def __init__(self, alive=True):
        self.alive = alive

    @property
    def pages(self):
        if not self.alive:
            raise RuntimeError("Target page, context or browser has been closed")
        return []


class FakePage:
    def __init__(self, closed=False, context_alive=True):
        self.closed = closed
        self.context = FakeContext(alive=context_alive)

    def is_closed(self):
        if not self.context.alive:
            raise RuntimeError("Target page, context or browser has been closed")
        return self.closed


class ClosedErrorTest(unittest.TestCase):
    def test_closed_error_markers(self):
        for msg in (
            "Target page, context or browser has been closed",
            "TargetClosedError: Target closed",
            "page has been closed",
            "Browser has been closed",
        ):
            self.assertTrue(is_closed_error(RuntimeError(msg)), msg)
        for msg in ("Timeout 30000ms exceeded", "locator.click: element detached", ""):
            self.assertFalse(is_closed_error(RuntimeError(msg)), msg)

    def test_page_loss_kind_distinguishes_tab_from_browser(self):
        self.assertEqual(page_loss_kind(FakePage(closed=False)), "open")
        self.assertEqual(page_loss_kind(FakePage(closed=True, context_alive=True)), "tab_closed")
        self.assertEqual(page_loss_kind(FakePage(closed=True, context_alive=False)), "browser_closed")

    def test_pre_submit_closed_error_stops_run_without_failing_item(self):
        verdict = classify_item_exception(
            RuntimeError("Target page, context or browser has been closed"))
        self.assertEqual(verdict["action"], "stop")
        self.assertEqual(verdict["status"], "pending")
        self.assertTrue(verdict["stop_run"])

    def test_post_submit_closed_error_is_submission_unknown(self):
        verdict = classify_item_exception(
            RuntimeError("has been closed"), maybe_submitted=True)
        self.assertEqual(verdict["action"], "mark_unknown")
        self.assertEqual(verdict["status"], "submission_unknown")

    def test_ordinary_exception_still_fails_only_that_item(self):
        verdict = classify_item_exception(RuntimeError("Timeout 5000ms exceeded"))
        self.assertEqual(verdict["action"], "failed")
        self.assertFalse(verdict["stop_run"])


class ClosedAfterItemSixSimulationTest(unittest.TestCase):
    """Reproduce the reported failure: page dies after item six."""

    def _run(self, items, checkpoint, *, die_on=None):
        results, failures = {}, 0
        stopped = ""
        attempted = []
        for key in items:
            if key in checkpoint.skip_ids():
                continue
            attempted.append(key)
            checkpoint.mark(key, "in_progress")
            try:
                if die_on == key:
                    current = FakePage(closed=True, context_alive=True)
                    # Any DOM interaction raises once the page is gone.
                    if current.is_closed():
                        raise RuntimeError("Target page, context or browser has been closed")
                results[key] = "submitted"
                checkpoint.mark(key, "submitted")
            except Exception as exc:
                verdict = classify_item_exception(exc)
                if verdict["action"] != "failed":
                    checkpoint.mark(key, "page_closed", reason=verdict["reason"])
                    stopped = verdict["reason"]
                    break
                failures += 1
        return results, failures, stopped, attempted

    def test_page_closed_after_six_items_leaves_rest_pending_with_zero_failures(self):
        items = [f"job-{i}" for i in range(1, 13)]
        with tempfile.TemporaryDirectory() as tmp:
            ckpt = PageCheckpoint(Path(tmp) / "indeed_checkpoint.json")
            results, failures, stopped, attempted = self._run(items, ckpt, die_on="job-7")
            self.assertEqual(sorted(results), [f"job-{i}" for i in range(1, 7)])
            self.assertEqual(failures, 0)
            self.assertEqual(stopped, "page_closed_pre_submit")
            self.assertEqual(attempted, [f"job-{i}" for i in range(1, 8)])
            self.assertEqual(ckpt.status("job-7"), "page_closed")
            self.assertEqual(ckpt.status("job-8"), "")
            self.assertEqual(ckpt.done_ids(), {f"job-{i}" for i in range(1, 7)})
            self.assertEqual(ckpt.unresolved_ids(), {"job-7"})

            # Restart: completed and interrupted items are never re-attempted.
            restarted = PageCheckpoint(Path(tmp) / "indeed_checkpoint.json")
            results2, failures2, stopped2, attempted2 = self._run(items, restarted)
            self.assertEqual(sorted(results2), sorted(f"job-{i}" for i in range(8, 13)))
            self.assertEqual(attempted2, [f"job-{i}" for i in range(8, 13)])
            self.assertEqual(failures2, 0)
            self.assertEqual(stopped2, "")

    def test_checkpoint_survives_corrupt_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "indeed_checkpoint.json"
            path.write_text("{not json", encoding="utf-8")
            ckpt = PageCheckpoint(path)
            self.assertEqual(ckpt.skip_ids(), set())
            ckpt.mark("job-1", "submitted")
            self.assertEqual(PageCheckpoint(path).done_ids(), {"job-1"})

    def test_driver_uses_page_recovery_and_checkpoint(self):
        self.assertIn("page_recovery.classify_item_exception", INDEED_DRIVER)
        self.assertIn("page_recovery.page_loss_kind", INDEED_DRIVER)
        self.assertIn("PageCheckpoint", INDEED_DRIVER)
        self.assertIn("_ckpt.skip_ids()", INDEED_DRIVER)
        self.assertIn("_ckpt.mark(jk, \"in_progress\"", INDEED_DRIVER)
        self.assertIn("blocked_reason = \"browser_closed\" if _loss != \"tab_closed\" else \"page_closed\"",
                      INDEED_DRIVER)
        # Shared CDP browser must never be closed by the driver.
        self.assertNotIn("browser.close()", INDEED_DRIVER)


if __name__ == "__main__":
    unittest.main()
