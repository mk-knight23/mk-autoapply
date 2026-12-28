"""Answer-rule expansions from the 2026-12-28 ledger audit + overflow dead-domain skip."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.common.form_filler import _option_matches, resolve_field_answer
from core.platforms.ats import overflow

PROFILE = {"country": "India", "city": "Pune", "state": "Maharashtra"}


class AnswerRuleExpansionTest(unittest.TestCase):
    def test_affiliated_with_is_no(self):
        self.assertEqual(
            resolve_field_answer("Have you ever been affiliated with Zscaler?*", {}, PROFILE), "No"
        )

    def test_procurement_question_is_no(self):
        self.assertEqual(
            resolve_field_answer(
                "Have you participated in a procurement or contract award decision for Horace Mann?*",
                {},
                PROFILE,
            ),
            "No",
        )

    def test_cities_available_to_work_returns_city(self):
        ans = resolve_field_answer("In what cities are you available to work?*", {}, PROFILE)
        self.assertEqual(ans, "Pune")

    def test_month_selects(self):
        self.assertEqual(resolve_field_answer("End date month*", {}, PROFILE), "December")
        self.assertEqual(resolve_field_answer("Start date month*", {}, PROFILE), "January")

    def test_option_matches_long_form_no(self):
        self.assertTrue(_option_matches("no, i do not require adjustments", "no"))
        self.assertTrue(_option_matches("no - i prefer not to answer", "no"))
        self.assertFalse(_option_matches("others", "no"))


class OverflowDeadDomainTest(unittest.TestCase):
    def test_name_not_resolved_is_skipped_expired(self):
        class Boom:
            def apply_to_job(self, **kwargs):
                raise RuntimeError("Page.goto: net::ERR_NAME_NOT_RESOLVED at https://x")

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(overflow._ATS_DRIVERS, {"greenhouse": Boom()}):
                res = overflow.apply_overflow_item(
                    page=None,
                    item={
                        "url": "https://job-boards.greenhouse.io/x/jobs/1",
                        "title": "AI Engineer",
                        "company": "Nobody Corp",
                        "ats": "greenhouse",
                    },
                    answer_bank={},
                    profile={},
                    send=False,
                    csv_path=str(Path(tmp) / "applications.csv"),
                )
        self.assertEqual(res["status"], "skipped")
        self.assertTrue(res["reason"].startswith("expired_posting:"))

    def test_other_exception_still_failed(self):
        class Boom:
            def apply_to_job(self, **kwargs):
                raise RuntimeError("something else broke")

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(overflow._ATS_DRIVERS, {"greenhouse": Boom()}):
                res = overflow.apply_overflow_item(
                    page=None,
                    item={
                        "url": "https://job-boards.greenhouse.io/x/jobs/2",
                        "title": "AI Engineer",
                        "company": "Nobody Corp 2",
                        "ats": "greenhouse",
                    },
                    answer_bank={},
                    profile={},
                    send=False,
                    csv_path=str(Path(tmp) / "applications.csv"),
                )
        self.assertEqual(res["status"], "failed")


if __name__ == "__main__":
    unittest.main()
