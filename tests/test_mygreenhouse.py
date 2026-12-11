"""Unit tests for the MyGreenhouse candidate portal driver (URLs, IDs, auth/captcha guards, dry-run)."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from core.platforms.mygreenhouse import (
    apply_to_job,
    build_search_url,
    extract_job_id_from_url,
    is_logged_in,
)


class _StubLocator:
    def __init__(self, count_val: int = 0, text: str = "", visible: bool = False):
        self._count = count_val
        self._text = text
        self._visible = visible

    @property
    def first(self):
        return self

    def count(self) -> int:
        return self._count

    def is_visible(self) -> bool:
        return self._visible

    def inner_text(self) -> str:
        return self._text

    def locator(self, _sel: str):
        return _StubLocator(0)

    def get_attribute(self, _name: str):
        return None


class TestMyGreenhouse(unittest.TestCase):
    def test_build_search_url_and_job_id_extraction(self) -> None:
        u1 = build_search_url("AI Engineer", work_type="remote", page_num=1)
        self.assertEqual(u1, "https://my.greenhouse.io/jobs/search?query=AI+Engineer&work_type%5B%5D=remote")

        u2 = build_search_url("LLM Engineer", work_type="", page_num=3)
        self.assertEqual(u2, "https://my.greenhouse.io/jobs/search?query=LLM+Engineer&page=3")

        self.assertEqual(
            extract_job_id_from_url("https://my.greenhouse.io/jobs/lazarusenterprises/5312032007?query=AI"),
            "lazarusenterprises:5312032007",
        )

    def test_is_logged_in_and_already_applied_skip(self) -> None:
        page = MagicMock()
        page.url = "https://my.greenhouse.io/dashboard"
        page.title.return_value = "MyGreenhouse"
        page.evaluate.return_value = "Home Profile Applications Jobs"

        def _loc(sel: str):
            if "applications" in sel or "profile" in sel:
                return _StubLocator(1, "Profile", True)
            if "body" in sel:
                return _StubLocator(1, "You applied to this job 2 days ago.", True)
            return _StubLocator(0)

        page.locator.side_effect = _loc
        self.assertTrue(is_logged_in(page))

        res = apply_to_job(
            page=page,
            job={"url": "https://my.greenhouse.io/jobs/acme/123456", "title": "AI Engineer", "company": "Acme"},
            answer_bank={},
            profile={"firstName": "Jane", "lastName": "Doe", "email": "jane@example.com"},
            send=False,
        )
        self.assertEqual(res["status"], "skipped")
        self.assertEqual(res["reason"], "already_applied")

    def test_navigation_error_returns_failed_cleanly(self) -> None:
        page = MagicMock()
        page.goto.side_effect = RuntimeError("Page.goto: net::ERR_NAME_NOT_RESOLVED at https://my.greenhouse.io/jobs/x/1")
        res = apply_to_job(
            page=page,
            job={"url": "https://my.greenhouse.io/jobs/x/1", "title": "AI Engineer", "company": "X"},
            answer_bank={},
            profile={"firstName": "Jane", "lastName": "Doe", "email": "jane@example.com"},
            send=False,
        )
        self.assertEqual(res["status"], "failed")
        self.assertTrue(res["reason"].startswith("navigation_error:"))


if __name__ == "__main__":
    unittest.main()
