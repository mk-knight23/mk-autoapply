"""Company duplicate guard: submission evidence blocks; attempts without submission are retry-eligible.

Policy (2026-12-23, owner-approved attempted-retry): a company is blocked only when the
ledger contains submission evidence (submitted / submission_unknown / needs_review /
ambiguous submit / portal already_applied). Non-ambiguous skipped/failed attempts no
longer block and are retried safely. Requisition-level checks still apply on top.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.common.company_guard import (
    ATTEMPTED_REASON,
    BLOCK_REASON,
    IN_PROGRESS_REASON,
    REQUISITION_REASON,
    applied_companies,
    canonical_url,
    claim_company,
    claim_for_application,
    clear_company_cache,
    company_identifiers,
    find_requisition_match,
    guard_reason,
    is_block_reason,
    is_company_applied,
    is_company_attempted,
    is_requisition_applied,
    normalize_company,
    normalize_title,
    release_company,
    requisition_tokens,
)


class TestCompanyGuard(unittest.TestCase):
    def setUp(self) -> None:
        clear_company_cache()
        self._tmp = tempfile.TemporaryDirectory()
        self.csv = Path(self._tmp.name) / "applications.csv"
        self.csv.write_text(
            "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
            "2026-12-15T09:00:00,ats,1,AI Engineer,Acme Inc,https://boards.greenhouse.io/acme/jobs/12345?gh_src=xyz,submitted,,x\n"
            "2026-12-15T09:01:00,indeed,2,ML Engineer,Beta Corp,https://www.indeed.com/viewjob?jk=abc,skipped,unanswered_required_question: Q,x\n"
            "2026-12-15T09:02:00,ats,3,Engineer,Gamma LLC,https://jobs.lever.co/gamma/11111111-2222-3333-4444-555555555555,failed,captcha_after_submit,x\n"
            "2026-12-15T09:03:00,mygreenhouse,4,Data Scientist,Delta Ltd,https://my.greenhouse.io/jobs/44,dry_run,,x\n"
            "2026-12-15T09:04:00,ziprecruiter,5,Platform Eng,Epsilon,https://www.ziprecruiter.com/jobs/eps,skipped,unavailable_offsite_ats,x\n"
            "2026-12-15T09:05:00,ats,6,Backend Engineer,Stripe,https://boards.greenhouse.io/stripe/jobs/777,submitted,,x\n"
            "2026-12-15T09:06:00,ats,7,Web Engineer,Acme Web,https://www.acme.io/careers/123,submitted,,x\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        clear_company_cache()
        self._tmp.cleanup()

    # ------------------------------------------------------------ normalisation

    def test_normalize_company_variants(self) -> None:
        self.assertEqual(normalize_company("Acme, Inc."), "acme")
        self.assertEqual(normalize_company("ACME LLC"), "acme")
        self.assertEqual(normalize_company("Acme (Remote)"), "acme")
        self.assertEqual(normalize_company("The Acme Corporation"), "acme")
        self.assertEqual(normalize_company("Acme Technologies"), "acmetechnologies")
        self.assertEqual(normalize_company("Scale AI"), normalize_company("Scaleai"))
        self.assertEqual(normalize_company("SCALE-AI, Inc."), "scaleai")
        self.assertEqual(normalize_company("Talkdesk2"), "talkdesk")
        self.assertEqual(normalize_company("  "), "")

    def test_normalize_title(self) -> None:
        self.assertEqual(normalize_title("AI Engineer (Remote)"), "ai engineer")
        self.assertEqual(normalize_title("Senior AI Engineer - Remote"), "senior ai engineer")
        self.assertNotEqual(normalize_title("AI Engineer"), normalize_title("Senior AI Engineer"))

    def test_canonical_url(self) -> None:
        self.assertEqual(
            canonical_url("https://www.Boards.Greenhouse.io/acme/jobs/12345/?utm_source=x&gh_src=y"),
            "boards.greenhouse.io/acme/jobs/12345?gh_src=y",
        )
        self.assertEqual(canonical_url(""), "")

    def test_requisition_tokens(self) -> None:
        self.assertIn("req:98765", requisition_tokens("https://boards.greenhouse.io/x/jobs?gh_jid=98765"))
        self.assertIn(
            "uuid:11111111-2222-3333-4444-555555555555",
            requisition_tokens("https://jobs.lever.co/gamma/11111111-2222-3333-4444-555555555555"),
        )

    def test_company_identifiers_name_domain_slug(self) -> None:
        self.assertIn("name:stripe", company_identifiers("Stripe", "https://boards.greenhouse.io/stripe/jobs/1"))
        self.assertIn("name:stripe", company_identifiers("Stripe Payments", "https://jobs.lever.co/stripe/abcdef"))
        self.assertIn("name:stripe", company_identifiers("", "https://jobs.ashbyhq.com/stripe/abc"))
        self.assertIn("dom:stripe.com", company_identifiers("", "https://careers.stripe.com/jobs/1"))
        self.assertIn("dom:stripe.com", company_identifiers("", company_domain="https://www.stripe.com/careers"))
        self.assertIn("name:stripe", company_identifiers("", "https://boards.greenhouse.io/embed/job_app?for=stripe&token=1"))

    # ---------------------------------------------------- mandatory company gate

    def test_one_company_blocks_other_roles_forever(self) -> None:
        # Acme already applied to one role → any other Acme role/url is company-blocked.
        self.assertEqual(
            guard_reason("Acme Inc", self.csv, title="Staff Data Engineer", url="https://boards.greenhouse.io/acme/jobs/99999"),
            BLOCK_REASON,
        )
        self.assertEqual(guard_reason("ACME LLC", self.csv), BLOCK_REASON)
        self.assertEqual(guard_reason("Acme", self.csv, title="Different Role"), BLOCK_REASON)
        self.assertTrue(is_block_reason(BLOCK_REASON))

    def test_ats_slug_blocks_different_company_spelling(self) -> None:
        # Stripe was applied via boards.greenhouse.io/stripe/... → name:stripe recorded.
        self.assertEqual(guard_reason("Stripe Payments", self.csv, url="https://jobs.lever.co/stripe/abcdef"), BLOCK_REASON)
        self.assertEqual(guard_reason("Stripe, Inc.", self.csv, title="Another Stripe Role"), BLOCK_REASON)
        self.assertEqual(guard_reason("Unrelated Corp", self.csv, url="https://jobs.lever.co/stripe/abcdef"), BLOCK_REASON)

    def test_domain_blocks_careers_pages_of_same_company(self) -> None:
        self.assertEqual(guard_reason("Acme Web Inc", self.csv, url="https://careers.acme.io/jobs/99"), BLOCK_REASON)
        self.assertEqual(guard_reason("Totally Different", self.csv, company_domain="acme.io"), BLOCK_REASON)
        # A lookalike domain must not match.
        self.assertEqual(guard_reason("Lookalike Co", self.csv, url="https://acme.io.evil.com/jobs/1"), "")

    def test_unattempted_companies_are_not_blocked(self) -> None:
        # dry_run never opened a form; unavailable_offsite_ats is a discovery-level skip.
        self.assertFalse(is_company_attempted("Delta Ltd", self.csv))
        self.assertFalse(is_company_attempted("Epsilon", self.csv))
        self.assertFalse(is_company_applied("Delta Ltd", self.csv))
        self.assertEqual(guard_reason("Delta Ltd", self.csv, title="Data Scientist"), "")
        self.assertEqual(guard_reason("Epsilon", self.csv, title="Platform Eng"), "")

    def test_formed_skip_is_retry_eligible(self) -> None:
        # Beta reached the Indeed screening form without a submission → no submission
        # evidence, so the company stays retry-eligible (approved 2026-12-23).
        self.assertTrue(is_company_attempted("Beta Corp", self.csv))  # diagnostic only
        self.assertFalse(is_company_applied("Beta Corp", self.csv))
        self.assertEqual(guard_reason("Beta Corp", self.csv, title="Another Beta Role"), "")
        self.assertTrue(is_block_reason(ATTEMPTED_REASON))  # legacy skip-reason classification

    def test_failed_attempts_without_submission_are_retry_eligible(self) -> None:
        # Stripe-style failed form_not_ready rows with zero submissions are safe to retry.
        fail_csv = Path(self._tmp.name) / "fail.csv"
        fail_csv.write_text(
            "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
            "2026-12-18T13:07:19,ats,8477558,Engineering Manager,Stripe,https://stripe.com/jobs/search?gh_jid=8477558,failed,form_not_ready,x\n"
            "2026-12-18T13:08:29,ats,8499408,AI Transformation Lead,Stripe,https://stripe.com/jobs/search?gh_jid=8499408,failed,form_not_ready,x\n"
            "2026-12-18T13:10:00,ats,9000001,Staff Engineer,Stripe,https://job-boards.greenhouse.io/stripe/jobs/9000001,skipped,no_submit_button,x\n",
            encoding="utf-8",
        )
        self.assertFalse(is_company_applied("Stripe", fail_csv))
        self.assertTrue(is_company_attempted("Stripe", fail_csv))  # diagnostic only
        self.assertEqual(guard_reason("Stripe, Inc.", fail_csv, title="Any Stripe Role"), "")
        self.assertEqual(guard_reason("Stripe Payments", fail_csv, url="https://jobs.lever.co/stripe/abc"), "")
        self.assertEqual(guard_reason("Anything", fail_csv, url="https://stripe.com/careers"), "")
        # A later real submission at the same company closes it permanently again.
        with fail_csv.open("a", encoding="utf-8") as fh:
            fh.write("2026-12-23T19:00:00,ats,9000002,AI Engineer,Stripe,"
                     "https://job-boards.greenhouse.io/stripe/jobs/9000002,submitted,,x\n")
        self.assertEqual(guard_reason("Stripe, Inc.", fail_csv, title="Another Stripe Role"), BLOCK_REASON)

    def test_ambiguous_failed_attempt_still_blocks(self) -> None:
        # captcha_after_submit may have landed → counts as submission evidence.
        self.assertTrue(is_company_applied("Gamma LLC", self.csv))
        self.assertEqual(guard_reason("Gamma LLC", self.csv, title="Another Role"), BLOCK_REASON)

    def test_submission_unknown_attempt_blocks_retry(self) -> None:
        unknown_csv = Path(self._tmp.name) / "unknown.csv"
        unknown_csv.write_text(
            "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
            "2026-12-23T10:00:00,ats,501,AI Engineer,UnkCo,https://boards.greenhouse.io/unkco/jobs/501,"
            "submission_unknown,ashby_unknown_result_after_submit,x\n",
            encoding="utf-8",
        )
        self.assertTrue(is_company_applied("UnkCo", unknown_csv))
        self.assertEqual(guard_reason("UnkCo", unknown_csv, title="Other Role"), BLOCK_REASON)

    def test_claim_for_application_allowed_for_attempted_only_company(self) -> None:
        # Beta Corp has only an unanswered-question skip: safe retry must be claimable.
        self.assertEqual(claim_for_application("Beta Corp", self.csv, owner="test", title="Another Role"), "")
        release_company("Beta Corp", self.csv, title="Another Role")

    def test_infra_failures_do_not_burn_company(self) -> None:
        # Chrome dying before the page was worked is not an attempt on the company.
        infra_csv = Path(self._tmp.name) / "infra.csv"
        infra_csv.write_text(
            "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
            "2026-12-18T13:06:21,ats,11,AI Engineer,CrashedCo,https://boards.greenhouse.io/crashedco/jobs/11,failed,"
            "Page.goto: Target page, context or browser has been closed,x\n",
            encoding="utf-8",
        )
        self.assertFalse(is_company_attempted("CrashedCo", infra_csv))
        self.assertEqual(guard_reason("CrashedCo", infra_csv, title="AI Engineer"), "")

    def test_already_applied_skip_counts_as_applied(self) -> None:
        seen_csv = Path(self._tmp.name) / "seen.csv"
        seen_csv.write_text(
            "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
            "2026-12-18T13:00:00,ats,21,AI Engineer,SeenCo,https://boards.greenhouse.io/seencо/jobs/21,skipped,already_applied,x\n",
            encoding="utf-8",
        )
        self.assertTrue(is_company_applied("SeenCo", seen_csv))
        self.assertEqual(guard_reason("SeenCo", seen_csv, title="Other"), BLOCK_REASON)

    def test_ambiguous_submit_counts_as_applied(self) -> None:
        self.assertTrue(is_company_applied("Gamma", self.csv))
        self.assertEqual(guard_reason("Gamma LLC", self.csv, title="Another Role"), BLOCK_REASON)

    def test_requisition_level_still_blocks_unknown_company(self) -> None:
        # Row 1 (ats, job_id 1) is applied; another company name with the same platform id
        # is blocked at requisition level.
        self.assertEqual(guard_reason("Unrelated", self.csv, job_id="1", platform="ats"), REQUISITION_REASON)
        row = find_requisition_match("Unrelated", self.csv, job_id="1", platform="ats")
        self.assertIsNotNone(row)
        self.assertIsNone(find_requisition_match("Unrelated", self.csv, job_id="1", platform="indeed"))
        self.assertTrue(is_requisition_applied("Acme Inc", self.csv, title="Staff Data Engineer", url="https://boards.greenhouse.io/acme/jobs/99999") is False)

    def test_applied_companies_reporting(self) -> None:
        self.assertEqual(applied_companies(self.csv), {"acme", "gamma", "stripe", "acmeweb"})

    def test_missing_file_is_empty(self) -> None:
        missing = Path(self._tmp.name) / "nope.csv"
        self.assertFalse(is_company_applied("Acme", missing))
        self.assertEqual(applied_companies(missing), set())

    def test_cache_refreshes_after_new_submission(self) -> None:
        self.assertFalse(is_company_applied("Delta Ltd", self.csv))
        with self.csv.open("a", encoding="utf-8") as fh:
            fh.write("2026-12-15T10:00:00,ats,9,Data Scientist,Delta Ltd,https://my.greenhouse.io/jobs/44,submitted,,x\n")
        self.assertTrue(is_company_applied("Delta Ltd", self.csv))

    # ----------------------------------------------------------------- claims

    def test_claims_are_per_company(self) -> None:
        self.assertTrue(claim_company("NewCo", self.csv, owner="ats", title="AI Engineer"))
        # Same company, different role → the SAME company claim (re-entrant for same pid).
        self.assertTrue(claim_company("NewCo", self.csv, owner="ats", title="Data Engineer"))
        claims_dir = Path(self._tmp.name) / "logs" / "company_claims"
        files = sorted(p.name for p in claims_dir.glob("newco*.json"))
        self.assertEqual(files, ["newco.json"])
        # Another live process holding the company claim blocks any role at that company.
        claim_file = claims_dir / "newco.json"
        info = json.loads(claim_file.read_text(encoding="utf-8"))
        info["pid"] = os.getppid()
        claim_file.write_text(json.dumps(info), encoding="utf-8")
        self.assertFalse(claim_company("NewCo", self.csv, owner="ats", title="AI Engineer"))
        self.assertFalse(claim_company("NewCo", self.csv, owner="ats", title="Product Engineer"))

    def test_claim_for_application_blocks_whole_company(self) -> None:
        self.assertEqual(claim_for_application("Acme", self.csv, title="AI Engineer"), BLOCK_REASON)
        self.assertEqual(claim_for_application("Acme", self.csv, title="Staff Prompt Engineer"), BLOCK_REASON)
        self.assertEqual(claim_for_application("FreshCo", self.csv, title="AI Engineer"), "")

    def test_in_progress_reason(self) -> None:
        self.assertTrue(claim_company("BusyCo", self.csv, owner="ats", title="AI Engineer"))
        claim_file = Path(self._tmp.name) / "logs" / "company_claims" / "busyco.json"
        info = json.loads(claim_file.read_text(encoding="utf-8"))
        info["pid"] = os.getppid()
        claim_file.write_text(json.dumps(info), encoding="utf-8")
        self.assertEqual(claim_for_application("BusyCo", self.csv, title="AI Engineer"), IN_PROGRESS_REASON)

    def test_release_frees_own_claim_only(self) -> None:
        self.assertTrue(claim_company("RelCo", self.csv, owner="ats", title="AI Engineer"))
        claim_file = Path(self._tmp.name) / "logs" / "company_claims" / "relco.json"
        info = json.loads(claim_file.read_text(encoding="utf-8"))
        info["pid"] = os.getppid()
        claim_file.write_text(json.dumps(info), encoding="utf-8")
        release_company("RelCo", self.csv, title="AI Engineer")
        self.assertTrue(claim_file.exists())
        info["pid"] = os.getpid()
        claim_file.write_text(json.dumps(info), encoding="utf-8")
        release_company("RelCo", self.csv, title="AI Engineer")
        self.assertFalse(claim_file.exists())

    def test_dead_pid_claim_is_reclaimed(self) -> None:
        self.assertTrue(claim_company("DeadCo", self.csv, owner="ats", title="AI Engineer"))
        path = Path(self._tmp.name) / "logs" / "company_claims" / "deadco.json"
        proc = subprocess.Popen(["/usr/bin/true"])
        proc.wait()
        info = json.loads(path.read_text(encoding="utf-8"))
        info["pid"] = proc.pid
        path.write_text(json.dumps(info), encoding="utf-8")
        self.assertTrue(claim_company("DeadCo", self.csv, owner="ats", title="AI Engineer"))

    def test_portal_hosts_never_become_company_domain_keys(self) -> None:
        self.assertEqual(company_identifiers("", "https://www.ziprecruiter.com/jobs/123"), set())
        self.assertEqual(company_identifiers("Acme", "https://www.indeed.com/viewjob?jk=1"), {"name:acme"})
        self.assertNotIn("dom:ziprecruiter.com", company_identifiers("Acme", "https://www.ziprecruiter.com/jobs/123"))

    def test_country_portal_hosts_never_become_company_domain_keys(self) -> None:
        for url in (
            "https://www.simplyhired.ca/job/abc123",
            "https://www.simplyhired.co.uk/job/abc123",
            "https://www.glassdoor.co.uk/Job/ai-engineer-x-123.htm",
            "https://www.glassdoor.co.nz/Job/x-123.htm",
            "https://hiringcafe.com/job/ai-engineer-acme-abc123?utm_source=mcp",
        ):
            ids = company_identifiers("Acme", url)
            self.assertEqual(ids, {"name:acme"}, url)

    def test_portal_url_row_does_not_block_every_job_on_that_portal(self) -> None:
        clear_company_cache()
        csv_path = Path(self._tmp.name) / "portal_ledger.csv"
        csv_path.write_text(
            "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
            "2026-12-27T00:25:00,hiringcafe,hc1,AI Agent Specialist,MoonTech,"
            "https://hiringcafe.com/job/ai-agent-specialist-moontech-abc,needs_review,"
            "unanswered_required_question: Address,x\n",
            encoding="utf-8",
        )
        self.assertEqual(
            guard_reason("MoonTech", csv_path=csv_path, platform="hiringcafe",
                         url="https://hiringcafe.com/job/ai-agent-specialist-moontech-abc"),
            BLOCK_REASON,
        )
        self.assertEqual(
            guard_reason("Some Other Co", csv_path=csv_path, platform="hiringcafe",
                         url="https://hiringcafe.com/job/ai-engineer-other-xyz", job_id="hc2"),
            "",
        )


if __name__ == "__main__":
    unittest.main()
