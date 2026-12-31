"""Regression tests for remote-board scraping, redirect resolution, and form upload/combobox fixes."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.common import form_filler as ff
from scripts.scrape import scrape_remote_boards as srb


class RemoteBoardsScraperTests(unittest.TestCase):
    """Ensure scrape_remote_boards harvests Arbeitnow/Remotive/Himalayas and resolves ATS destinations."""

    def test_resolve_ats_destination_follows_redirect_and_html_anchor(self) -> None:
        resp1 = MagicMock(url="https://www.arbeitnow.com/jobs/ai-engineer", text='<a href="https://www.arbeitnow.com/jobs/ai-engineer/apply">Apply</a>')
        resp2 = MagicMock(url="https://jobs.ashbyhq.com/acme/1234", text="")
        with patch.object(srb.curl_requests, "get", side_effect=[resp1, resp2]) as mock_get:
            dest = srb.resolve_ats_destination("https://www.arbeitnow.com/jobs/ai-engineer")
        self.assertEqual(dest, "https://jobs.ashbyhq.com/acme/1234")
        self.assertEqual(mock_get.call_count, 2)

    def test_scrape_remote_boards_records_extended_ats_families(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            q = Path(td) / "browser.jsonl"
            ats = Path(td) / "ats_overflow.jsonl"
            with patch.object(srb, "fetch_remotive", return_value=[]), \
                 patch.object(srb, "fetch_himalayas", return_value=[]), \
                 patch.object(
                     srb,
                     "fetch_arbeitnow",
                     return_value=[
                         {
                             "platform": "arbeitnow",
                             "id": "tether-1",
                             "title": "AI Engineer",
                             "company": "Tether",
                             "location": "Remote",
                             "url": "https://tether.recruitee.com/o/ai-engineer/c/new",
                         }
                     ],
                 ):
                added = srb.scrape_remote_boards(queue_path=str(q), limit_per_board=10, ats_queue=str(ats), resolve_ats=True)
            self.assertEqual(added, 1)
            self.assertIn("tether.recruitee.com", q.read_text(encoding="utf-8"))
            self.assertIn("recruitee", ats.read_text(encoding="utf-8"))


class FormFillerRegressionTests(unittest.TestCase):
    """Verify template file inputs, long dropdown commit slices, and non-input listbox ids."""

    def test_commit_dropdown_choice_scans_beyond_30_options(self) -> None:
        options = [str(y) for y in range(1975, 2031)]  # index of "2022" is 47 > 30
        chosen: list[int] = []

        class _FakeOpt:
            def __init__(self, idx: int) -> None:
                self._idx = idx

            def click(self, **kwargs):
                chosen.append(self._idx)

        class _FakeOpts:
            def count(self) -> int:
                return len(options)

            def evaluate_all(self, _js: str):
                return options

            def nth(self, idx: int):
                return _FakeOpt(idx)

        fake_page = MagicMock()
        fake_root = MagicMock()
        with patch.object(ff, "_menu_options", return_value=_FakeOpts()):
            ok = ff._commit_dropdown_choice(fake_page, fake_root, "2022")
        self.assertTrue(ok)
        self.assertEqual(chosen, [options.index("2022")])

    def test_recruitee_template_covershot_file_input_does_not_abort(self) -> None:
        class _FakeFile:
            def __init__(self, accept: str, ctx: str, has_files: bool, fail: bool) -> None:
                self._accept = accept
                self._ctx = ctx
                self._has_files = has_files
                self._fail = fail

            def evaluate(self, js: str):
                if "files.length" in js:
                    return self._has_files
                return self._ctx

            def get_attribute(self, name: str, timeout: int = 3000):
                if name == "accept":
                    return self._accept
                return None

            def set_input_files(self, path: str, timeout: int = 10000):
                if self._fail:
                    raise TimeoutError("hidden template")

        files = [
            _FakeFile("application/pdf", "Resume Change file", True, False),
            _FakeFile("{{covershot_accept_string}}", "{{string('upload-covershot')}}", False, True),
        ]

        class _FakeFilesLoc:
            def count(self):
                return len(files)

            def nth(self, i: int):
                return files[i]

        class _EmptyLoc:
            def count(self):
                return 0

        fake_root = MagicMock()
        fake_root.locator.side_effect = lambda sel: _FakeFilesLoc() if sel == 'input[type="file"]' else _EmptyLoc()
        fake_page = MagicMock()
        with tempfile.NamedTemporaryFile(suffix=".pdf") as tmp, \
             patch.object(ff, "dismiss_cookie_banner"), \
             patch.object(ff, "select_resume_for_job", return_value=tmp.name):
            ok, _filled, reason = ff._fill_form_fields_impl(
                fake_root,
                fake_page,
                {},
                {"firstName": "Musharraf", "resume": tmp.name},
                answers_path=None,
                require_all_required=True,
            )
        self.assertTrue(ok)
        self.assertEqual(reason, "")


if __name__ == "__main__":
    unittest.main()
