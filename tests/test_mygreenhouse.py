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

    def test_portaled_react_select_menu_on_page_is_found_when_root_is_form_locator(self) -> None:
        from playwright.sync_api import FrameLocator
        from core.common import form_filler as ff

        class _OptLoc:
            def __init__(self, n: int) -> None:
                self._n = n

            def count(self) -> int:
                return self._n

        class _MenuLoc:
            def __init__(self, opt_n: int) -> None:
                self._opt_n = opt_n
                self.last = self

            def count(self) -> int:
                return self._opt_n

            def locator(self, _sel: str):
                return _OptLoc(self._opt_n)

        class _Root:
            def __init__(self, menus: dict[str, int]) -> None:
                self._menus = menus

            def locator(self, sel: str):
                return _MenuLoc(self._menus.get(sel, 0))

        form_root = _Root({})
        top_page = _Root({'#react-select-5-listbox:visible [role="option"]': 2, ".select__menu:visible": 2})

        # Empty form_root falls back to top_page for portaled react-select menus.
        opts = ff._menu_options(form_root, page=top_page, cb_id="react-select-5-input")
        self.assertEqual(opts.count(), 2)

        # An iframe FrameLocator must NEVER leak to outer page menus.
        fake_frame = MagicMock(spec=FrameLocator)
        fake_frame.locator.side_effect = lambda sel: _MenuLoc(0)
        opts_iframe = ff._menu_options(fake_frame, page=top_page, cb_id="react-select-5-input")
        self.assertEqual(opts_iframe.count(), 0)

    def test_state_live_in_and_cover_letter_file_skip(self) -> None:
        from core.common import form_filler as ff

        self.assertEqual(ff.resolve_field_answer("What state do you live in?*", {}, {"country": "India"}), "Outside US (India)")
        self.assertEqual(ff.resolve_field_answer("State of Residence*", {}, {"country": "India"}), "Outside US (India)")
        self.assertEqual(ff.resolve_field_answer("Residing State*", {}, {"country": "India"}), "Outside US (India)")
        self.assertEqual(ff.resolve_field_answer("What is your desired compensation? (must be a numerical value)*", {"Desired Salary": "120000"}, {}), "120000")
        self.assertTrue(ff._option_matches("outside of united states and costa rica", "india"))
        self.assertFalse(ff._option_matches("costa rica", "india"))

        class _FileLoc:
            def count(self) -> int:
                return 1

            def nth(self, _i: int):
                return self

            def evaluate(self, expr: str):
                if "files.length" in expr:
                    return False
                return "Attach Cover Letter"

            def get_attribute(self, attr: str):
                return "cover_letter" if attr in ("id", "name") else None

            def set_input_files(self, _path: str) -> None:
                raise AssertionError("must not upload resume into cover_letter input")

        class _PageRoot:
            def locator(self, sel: str):
                if sel == 'input[type="file"]':
                    return _FileLoc()
                loc = MagicMock()
                loc.count.return_value = 0
                return loc

        root = _PageRoot()
        ok, filled, _ = ff.fill_form_fields(root, root, {}, {"resumePath": __file__}, require_all_required=False)
        self.assertTrue(ok)
        self.assertEqual(filled, 0)


if __name__ == "__main__":
    unittest.main()
