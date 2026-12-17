"""Milestone accounting tests (500 per platform) — core/common/milestones.py."""

from __future__ import annotations

import unittest

from core.common.milestones import (
    TARGET_PER_PLATFORM,
    milestone_platform,
    render_markdown,
    summarize,
)


def _row(**kw):
    base = {
        "timestamp": "2026-12-17T10:00:00",
        "platform": "wellfound",
        "job_id": "1",
        "title": "AI Engineer",
        "company": "Acme",
        "url": "https://wellfound.com/jobs/1",
        "status": "submitted",
        "reason": "",
        "application_id": "",
    }
    base.update(kw)
    return base


class TestMilestoneSummary(unittest.TestCase):
    def test_only_confirmed_unique_submissions_count(self):
        rows = [
            _row(platform="wellfound", job_id="1", status="submitted"),
            _row(platform="wellfound", job_id="1", status="submitted"),  # duplicate ledger row
            _row(platform="wellfound", job_id="2", status="skipped", reason="red_qualification_blocker: x"),
            _row(platform="wellfound", job_id="3", status="failed", reason="timeout_after_submit"),
            _row(platform="wellfound", job_id="4", status="dry_run", reason="dry_run"),
        ]
        rep = summarize(rows, today="2026-12-17")
        wf = rep["platforms"]["wellfound"]
        self.assertEqual(wf["confirmed_total"], 1)
        self.assertEqual(wf["confirmed_today"], 1)
        self.assertEqual(wf["confirmed_week"], 1)
        self.assertEqual(wf["remaining"], TARGET_PER_PLATFORM - 1)
        self.assertEqual(wf["milestone_status"], "In Progress")
        self.assertEqual(rep["confirmed_total"], 1)

    def test_ats_rows_attribute_to_ats_platforms(self):
        rows = [
            _row(platform="ats", job_id="a", url="https://boards.greenhouse.io/x/jobs/123", status="submitted"),
            _row(platform="ats", job_id="b", url="https://jobs.lever.co/x/uuid-1", status="submitted"),
            _row(platform="ats", job_id="c", url="https://jobs.ashbyhq.com/x/abc", status="submitted"),
            _row(platform="ats", job_id="d", url="https://apply.workable.com/x/j/1", status="submitted"),
            _row(platform="mygreenhouse", job_id="m1", url="https://my.greenhouse.io/jobs/9", status="submitted"),
            _row(platform="glassdoor", job_id="g1", status="submitted"),
        ]
        rep = summarize(rows, today="2026-12-17")
        self.assertEqual(rep["platforms"]["greenhouse"]["confirmed_total"], 2)  # ats + mygreenhouse
        self.assertEqual(rep["platforms"]["lever"]["confirmed_total"], 1)
        self.assertEqual(rep["platforms"]["ashby"]["confirmed_total"], 1)
        self.assertEqual(rep["other_platforms_submitted"].get("workable"), 1)
        self.assertEqual(rep["other_platforms_submitted"].get("glassdoor"), 1)

    def test_duplicates_prevented_and_pending_failures(self):
        rows = [
            _row(platform="indeed", job_id="1", status="skipped", reason="requisition_already_applied"),
            _row(platform="indeed", job_id="2", status="skipped", reason="already_applied"),
            _row(platform="indeed", job_id="3", status="skipped",
                 reason="unanswered_required_question: Are you a U.S. Citizen?"),
            _row(platform="indeed", job_id="4", status="failed", reason="Page.goto timeout"),
        ]
        rep = summarize(rows, today="2026-12-17")
        ind = rep["platforms"]["indeed"]
        self.assertEqual(ind["duplicates_prevented"], 2)
        self.assertEqual(ind["pending"], 1)
        self.assertEqual(ind["failed"], 1)
        self.assertEqual(ind["recoverable_failures"], 1)
        self.assertIn("unanswered_required_question", ind["main_failure_reason"])

    def test_milestone_status_target_achieved(self):
        rows = [_row(platform="ziprecruiter", job_id=str(i)) for i in range(TARGET_PER_PLATFORM)]
        rep = summarize(rows, today="2026-12-17")
        zr = rep["platforms"]["ziprecruiter"]
        self.assertEqual(zr["confirmed_total"], TARGET_PER_PLATFORM)
        self.assertEqual(zr["remaining"], 0)
        self.assertEqual(zr["milestone_status"], "Target Achieved")
        self.assertEqual(zr["pct"], 100.0)

    def test_week_window_and_discovery_only_flag(self):
        rows = [
            _row(platform="wellfound", job_id="1", timestamp="2026-12-10T08:00:00"),
            _row(platform="wellfound", job_id="2", timestamp="2026-12-17T08:00:00"),
        ]
        rep = summarize(rows, today="2026-12-17")
        wf = rep["platforms"]["wellfound"]
        self.assertEqual(wf["confirmed_total"], 2)
        self.assertEqual(wf["confirmed_today"], 1)
        self.assertEqual(wf["confirmed_week"], 1)  # 12-11..12-17 window excludes 12-10
        self.assertTrue(rep["platforms"]["hiringcafe"]["discovery_only"])
        self.assertTrue(rep["platforms"]["googlejobs"]["discovery_only"])
        self.assertFalse(wf["discovery_only"])

    def test_milestone_platform_mapping(self):
        self.assertEqual(milestone_platform({"platform": "MyGreenhouse"}), "greenhouse")
        self.assertEqual(milestone_platform({"platform": "ats", "url": "https://jobs.lever.co/a/b"}), "lever")
        self.assertEqual(milestone_platform({"platform": "indeed"}), "indeed")

    def test_render_markdown_contains_rows(self):
        rep = summarize([_row()], today="2026-12-17")
        md = render_markdown(rep)
        self.assertIn("| wellfound |", md)
        self.assertIn("Target:", md)


if __name__ == "__main__":
    unittest.main()
