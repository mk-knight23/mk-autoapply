"""Fake-object tests for NaukriGulf login skip + navigation retry and SimplyHired overflow."""

from __future__ import annotations

import contextlib
import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from core.platforms.naukrigulf import driver as ng
from core.platforms import portal_handoff as ph


API_OK = {
    "status": 200,
    "json": {
        "status": 200,
        "layerCode": 200,
        "message": "You have Applied on the Job",
        "layerData": None,
        "cqData": None,
    },
}


class _FakeLocator:
    def __init__(self, body: str) -> None:
        self._body = body

    @property
    def first(self):
        return self

    def inner_text(self, timeout=None) -> str:
        return self._body


class _FakePage:
    def __init__(self, url: str = "", body: str = "", goto_script=None, api_payload=None) -> None:
        self.url = url
        self.body = body
        self.goto_script = list(goto_script or [])
        self.goto_calls: list[str] = []
        self.api_payload = api_payload if api_payload is not None else API_OK

    def goto(self, url, wait_until=None, timeout=None):
        self.goto_calls.append(url)
        action = self.goto_script.pop(0) if self.goto_script else "ok"
        if isinstance(action, Exception):
            raise action
        if callable(action):
            action(self)
        elif isinstance(action, str) and action != "ok":
            self.url = action
        else:
            self.url = url

    def wait_for_timeout(self, ms):
        return None

    def locator(self, selector):
        return _FakeLocator(self.body)

    def evaluate(self, script, arg=None):
        return self.api_payload


def _set_url(url):
    def _action(page):
        page.url = url
    return _action


@contextlib.contextmanager
def _in_temp_cwd():
    old = os.getcwd()
    with tempfile.TemporaryDirectory() as td:
        os.chdir(td)
        try:
            yield Path(td)
        finally:
            os.chdir(old)


def _ledger_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


class TestNaukriGulfLoginSkip(unittest.TestCase):
    def _run(self, page: _FakePage):
        with _in_temp_cwd() as td:
            queue = td / "queue_naukrigulf.jsonl"
            queue.write_text(
                json.dumps({
                    "job_id": "naukrigulf:123",
                    "title": "ML Engineer",
                    "company": "Synthetic LLC",
                    "url": "https://www.naukrigulf.com/ml-engineer-job",
                }) + "\n",
                encoding="utf-8",
            )
            csv_path = td / "applications.csv"
            with patch("time.sleep"), patch.object(ng, "COOLDOWN_PATH", td / "cooldown.txt"):
                counts = ng.apply_from_queue(
                    page, queue, send=True, target=5, csv_path=csv_path, profile={"yearsOfExperience": 3},
                )
            return counts, _ledger_rows(csv_path)

    def test_login_redirect_url_is_deterministic_skip_without_retry(self) -> None:
        page = _FakePage(
            goto_script=[_set_url("https://www.naukrigulf.com/jobseeker/login?redirect=%2Fjob")],
            body="Login to apply to this job",
        )
        counts, rows = self._run(page)
        self.assertEqual(counts["skipped"], 1)
        self.assertEqual(counts["failed"], 0)
        self.assertEqual(len(page.goto_calls), 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "skipped")
        self.assertEqual(rows[0]["reason"], "naukrigulf_login_required")

    def test_login_page_text_without_url_redirect_is_skip(self) -> None:
        page = _FakePage(url="https://www.naukrigulf.com/ml-engineer-job", body="Please sign in to continue")
        counts, rows = self._run(page)
        self.assertEqual(counts["skipped"], 1)
        self.assertEqual(counts["failed"], 0)
        self.assertEqual(rows[0]["reason"], "naukrigulf_login_required")

    def test_login_url_from_failed_navigation_is_not_retried(self) -> None:
        page = _FakePage(
            url="https://www.naukrigulf.com/login",
            goto_script=[Exception("Timeout 45000ms exceeded")],
        )
        counts, rows = self._run(page)
        self.assertEqual(counts["skipped"], 1)
        self.assertEqual(counts["failed"], 0)
        self.assertEqual(len(page.goto_calls), 1)
        self.assertEqual(rows[0]["reason"], "naukrigulf_login_required")

    def test_classify_apply_result_login(self) -> None:
        status, reason = ng.classify_apply_result(
            "https://www.naukrigulf.com/jobseeker/login?x=1", "login to apply"
        )
        self.assertEqual((status, reason), ("skipped", "naukrigulf_login_required"))
        self.assertTrue(ng.is_login_page("https://www.naukrigulf.com/job/x", "Jobseeker Login"))
        self.assertFalse(ng.is_login_page("https://www.naukrigulf.com/job/x", "Experience\n3 - 5 Years"))


class TestNaukriGulfTransientRetry(unittest.TestCase):
    def _run(self, page: _FakePage):
        with _in_temp_cwd() as td:
            queue = td / "queue_naukrigulf.jsonl"
            queue.write_text(
                json.dumps({
                    "job_id": "naukrigulf:456",
                    "title": "Data Engineer",
                    "company": "Synthetic Co",
                    "url": "https://www.naukrigulf.com/data-engineer-job",
                }) + "\n",
                encoding="utf-8",
            )
            csv_path = td / "applications.csv"
            with patch("time.sleep"), patch.object(ng, "COOLDOWN_PATH", td / "cooldown.txt"):
                counts = ng.apply_from_queue(
                    page, queue, send=True, target=5, csv_path=csv_path, profile={"yearsOfExperience": 3},
                )
            return counts, _ledger_rows(csv_path)

    def test_transient_nav_error_retries_once_then_submits(self) -> None:
        page = _FakePage(
            goto_script=[Exception("Page.goto: net::ERR_CONNECTION_RESET")],
            body="Experience\n3 - 5 Years\nApply",
        )
        counts, rows = self._run(page)
        self.assertEqual(len(page.goto_calls), 2)
        self.assertEqual(counts["submitted"], 1)
        self.assertEqual(counts["failed"], 0)
        self.assertEqual(rows[0]["status"], "submitted")

    def test_two_transient_nav_errors_return_nav_error_after_one_retry(self) -> None:
        page = _FakePage(
            goto_script=[
                Exception("Page.goto: net::ERR_TIMED_OUT"),
                Exception("Page.goto: Timeout 45000ms exceeded"),
            ],
            body="irrelevant",
        )
        counts, rows = self._run(page)
        self.assertEqual(len(page.goto_calls), 2)
        self.assertEqual(counts["failed"], 1)
        self.assertEqual(counts["submitted"], 0)
        self.assertTrue(rows[0]["reason"].startswith("naukrigulf_nav_error"))

    def test_non_transient_error_is_not_retried(self) -> None:
        page = _FakePage(goto_script=[Exception("Page has been closed")], body="")
        ok, msg, _, _ = ng.navigate_job_page(page, "https://www.naukrigulf.com/job/x")
        self.assertFalse(ok)
        self.assertIn("closed", msg.lower())
        self.assertEqual(len(page.goto_calls), 1)


class TestSimplyHiredOverflowRecording(unittest.TestCase):
    def _page(self, url: str):
        page = MagicMock()
        page.url = url
        page.title.return_value = ""
        page.evaluate.return_value = ""
        return page

    def test_offsite_destination_is_recorded_to_ats_overflow(self) -> None:
        from core.platforms.ats import overflow

        orig_record = overflow.record_overflow_url
        page = self._page("https://www.simplyhired.com/job/1")
        target = self._page("https://boards.greenhouse.io/acme/jobs/123")
        with tempfile.TemporaryDirectory() as td:
            queue_path = Path(td) / "ats_overflow.jsonl"
            with patch.object(ph, "dismiss_cookie_consent"), \
                    patch.object(ph, "_click_apply", return_value=(True, "Apply")), \
                    patch.object(ph, "_await_apply_tab", return_value=target), \
                    patch(
                        "core.platforms.ats.overflow.record_overflow_url",
                        side_effect=lambda *a, **kw: orig_record(
                            *a, queue_path=str(queue_path), **kw
                        ),
                    ) as rec:
                result = ph.apply_via_portal(
                    page, page.url, "simplyhired", {}, {},
                    job_title="Engineer", company="Acme",
                )
            self.assertEqual(result["reason"], "unavailable_offsite_ats")
            self.assertEqual(result["offsite_url"], "https://boards.greenhouse.io/acme/jobs/123")
            self.assertEqual(rec.call_count, 1)
            args = rec.call_args.args
            self.assertEqual(args[:4], (
                "simplyhired", "Engineer", "Acme", "https://boards.greenhouse.io/acme/jobs/123",
            ))
            rows = [json.loads(line) for line in queue_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["source"], "simplyhired")
            self.assertEqual(rows[0]["ats"], "greenhouse")
            self.assertEqual(rows[0]["company"], "Acme")

    def test_staying_on_simplyhired_page_is_not_recorded_as_offsite(self) -> None:
        page = self._page("https://www.simplyhired.com/job/1")
        target = self._page("https://www.simplyhired.com/job/1")
        with patch.object(ph, "dismiss_cookie_consent"), \
                patch.object(ph, "_click_apply", return_value=(True, "Apply")), \
                patch.object(ph, "_await_apply_tab", return_value=target), \
                patch("core.platforms.ats.overflow.record_overflow_url") as rec:
            result = ph.apply_via_portal(page, page.url, "simplyhired", {}, {}, company="Acme")
        rec.assert_not_called()
        self.assertEqual(result["reason"], "unavailable_offsite_ats")
        self.assertNotIn("offsite_url", result)


if __name__ == "__main__":
    unittest.main()
