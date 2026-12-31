"""Direct Career Apply: ATS detection, exact job matching, career target resolution, dispatch."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.direct import ats, engine, matching, resolver, statuses


class TestAtsDetection(unittest.TestCase):
    def test_detects_major_vendors(self) -> None:
        cases = {
            "https://boards.greenhouse.io/acme/jobs/123": "greenhouse",
            "https://job-boards.greenhouse.io/acme/jobs/123": "greenhouse",
            "https://careers.acme.com/job?gh_jid=12345": "greenhouse",
            "https://my.greenhouse.io/dashboard": "mygreenhouse",
            "https://jobs.lever.co/acme/abc-123": "lever",
            "https://jobs.ashbyhq.com/acme/abc/application": "ashby",
            "https://apply.workable.com/acme/j/XYZ/apply/": "workable",
            "https://acme.teamtailor.com/jobs/1": "teamtailor",
            "https://acme.breezy.hr/p/abc": "breezy",
            "https://jobs.smartrecruiters.com/Acme/123": "smartrecruiters",
            "https://acme.bamboohr.com/careers/123": "bamboohr",
            "https://acme.wd1.myworkdayjobs.com/en-US/Careers/job/123": "workday",
            "https://careers-acme.icims.com/jobs/123/job": "icims",
            "https://jobs.jobvite.com/acme/job/abc": "jobvite",
            "https://acme.recruitee.com/o/ai-engineer": "recruitee",
            "https://acme.applytojob.com/apply/abc": "jazzhr",
            "https://acme.jobs.personio.de/job/123": "personio",
            "https://career5.successfactors.eu/career?company=acme": "successfactors",
            "https://acme.fa.oraclecloud.com/hcmUI/CandidateExperience": "oracle",
            "https://careers.acme.com/apply": "custom",
        }
        for url, expected in cases.items():
            self.assertEqual(ats.detect_ats(url), expected, url)

    def test_detects_from_html_embed(self) -> None:
        self.assertEqual(ats.detect_ats("https://careers.acme.com/apply", '<script src="https://boards.greenhouse.io/embed/job_board.js">'), "greenhouse")
        self.assertEqual(ats.detect_ats("https://careers.acme.com/apply", "<div data-lever></div>"), "custom")

    def test_supported_set_matches_real_drivers(self) -> None:
        self.assertEqual(set(ats.SUPPORTED_ATS), {"greenhouse", "lever", "ashby", "workable", "teamtailor", "smartrecruiters"})
        self.assertTrue(ats.is_supported_ats("smartrecruiters"))
        self.assertTrue(ats.is_supported_ats("greenhouse"))
        self.assertFalse(ats.is_supported_ats("workday"))


class TestExactJobMatching(unittest.TestCase):
    def test_normalize_title_synonyms(self) -> None:
        self.assertEqual(matching.normalize_title("AI Engineer"), matching.normalize_title("Artificial Intelligence Engineer"))
        self.assertEqual(matching.normalize_title("GenAI Engineer"), matching.normalize_title("Generative AI Engineer"))
        self.assertEqual(matching.normalize_title("Full-Stack AI Engineer"), matching.normalize_title("AI Full-Stack Engineer"))

    def test_requisition_id_extraction(self) -> None:
        self.assertEqual(matching.extract_requisition_id("https://boards.greenhouse.io/acme/jobs/12345?gh_jid=555"), "555")
        self.assertEqual(matching.extract_requisition_id("https://jobs.ashbyhq.com/acme/0f8b3c2a-1c2d-4e5f-8a9b-1234567890ab"), "0f8b3c2a-1c2d-4e5f-8a9b-1234567890ab")
        self.assertEqual(matching.extract_requisition_id("https://jobs.lever.co/acme/abcdef16"), "abcdef16")
        self.assertEqual(matching.extract_requisition_id("https://acme.com/jobs/12345-senior-ai-engineer"), "12345")

    def test_match_outcomes(self) -> None:
        job = {"title": "AI Engineer", "external_url": "https://boards.greenhouse.io/acme/jobs/12345", "location": "Remote"}
        self.assertEqual(matching.match_job(job, {"title": "Something else", "url": "https://boards.greenhouse.io/acme/jobs/12345"}), matching.EXACT_MATCH)
        self.assertEqual(matching.match_job(job, {"title": "Artificial Intelligence Engineer", "url": "https://boards.greenhouse.io/acme/jobs/999"}), matching.VERIFIED_MATCH)
        self.assertEqual(matching.match_job(job, {"title": "AI Engineer, Backend Platform", "url": "https://boards.greenhouse.io/acme/jobs/99"}), matching.AMBIGUOUS_MATCH)
        self.assertEqual(matching.match_job(job, {"title": "Product Designer", "url": "https://boards.greenhouse.io/acme/jobs/7"}), matching.NOT_FOUND)
        self.assertEqual(matching.match_job(job, {"title": "AI Engineer", "expired": True}), matching.EXPIRED)
        self.assertEqual(matching.match_job(job, {"title": "AI Engineer", "text": "This job is no longer accepting applications"}), matching.EXPIRED)

    def test_should_proceed_only_verified(self) -> None:
        self.assertTrue(matching.should_proceed(matching.EXACT_MATCH))
        self.assertTrue(matching.should_proceed(matching.VERIFIED_MATCH))
        self.assertFalse(matching.should_proceed(matching.AMBIGUOUS_MATCH))
        self.assertFalse(matching.should_proceed(matching.NOT_FOUND))


class TestCareerResolver(unittest.TestCase):
    def test_career_url_candidates(self) -> None:
        urls = resolver.career_url_candidates("https://acme.com/")
        self.assertIn("https://acme.com/careers", urls)
        self.assertIn("https://acme.com/jobs", urls)
        self.assertIn("https://careers.acme.com", urls)
        self.assertIn("https://jobs.acme.com", urls)

    def test_domain_matches(self) -> None:
        self.assertTrue(resolver.domain_matches("https://careers.acme.com/jobs/1", "acme.com"))
        self.assertTrue(resolver.domain_matches("https://acme.com/careers", "https://acme.com"))
        self.assertFalse(resolver.domain_matches("https://acme.evil.com/careers", "acme.com"))

    def test_priority_external_then_cache_then_probe_then_portal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = resolver.CareerCache(Path(tmp) / "career_cache.json")
            t = resolver.resolve_career_target(
                {"title": "AI Engineer", "company": "Acme", "external_url": "https://boards.greenhouse.io/acme/jobs/1", "listing_url": "https://indeed.com/viewjob?jk=1"},
                cache=cache,
            )
            self.assertEqual(t["method"], "external_url")
            self.assertTrue(t["ats"] in ("greenhouse", "custom"))
            self.assertEqual(t["ats"], "greenhouse")

            cache.put("Acme", job_url="https://boards.greenhouse.io/acme/jobs/55", listing_title="AI Engineer", verified=True)
            t2 = resolver.resolve_career_target(
                {"title": "AI Engineer", "company": "Acme", "listing_url": "https://indeed.com/viewjob?jk=2"}, cache=cache
            )
            self.assertEqual(t2["method"], "cache")
            self.assertEqual(t2["url"], "https://boards.greenhouse.io/acme/jobs/55")

            probed: list[str] = []

            def fake_probe(url: str) -> dict:
                probed.append(url)
                if url.endswith("/careers"):
                    return {"ok": True, "status": 200, "url": url, "html": "careers"}
                return {"ok": False, "status": 404, "url": url, "html": ""}

            t3 = resolver.resolve_career_target(
                {"title": "AI Engineer", "company": "Beta", "company_domain": "beta.com", "listing_url": "https://indeed.com/viewjob?jk=3"},
                cache=cache, probe=fake_probe,
            )
            self.assertEqual(t3["method"], "career_domain_probe")
            self.assertEqual(t3["url"], "https://beta.com/careers")
            self.assertTrue(probed)

            t4 = resolver.resolve_career_target(
                {"title": "AI Engineer", "company": "Gamma", "listing_url": "https://indeed.com/viewjob?jk=4"}, cache=cache
            )
            self.assertEqual(t4["method"], "portal_fallback")
            self.assertEqual(t4["url"], "https://indeed.com/viewjob?jk=4")


class TestDirectEngine(unittest.TestCase):
    def test_dispatch_supported_ats_to_driver(self) -> None:
        from unittest.mock import MagicMock

        fake_driver = MagicMock()
        fake_driver.apply_to_job.return_value = {"status": "submitted", "reason": "", "application_id": "app-1", "url": "https://boards.greenhouse.io/acme/jobs/1"}
        result = engine.apply_direct_job(
            page=MagicMock(),
            job={"title": "AI Engineer", "company": "Acme", "external_url": "https://boards.greenhouse.io/acme/jobs/1"},
            answer_bank={},
            profile={"firstName": "Kazi"},
            send=True,
            config={"direct_career_apply": True, "enable_career_cache": False},
            drivers={"greenhouse": fake_driver},
            cache_path="unused.json",
        )
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(result["ats"], "greenhouse")
        self.assertEqual(result["application_method"], "direct")
        self.assertEqual(result["vocab_status"], statuses.APPLIED_DIRECT)
        fake_driver.apply_to_job.assert_called_once()

    def test_custom_ats_uses_generic_form_handler(self) -> None:
        from unittest.mock import MagicMock

        with patch("core.direct.engine.apply_generic_form", return_value={"status": "submitted", "reason": "", "application_id": "", "url": "https://careers.acme.com/apply"}) as mock_generic:
            result = engine.apply_direct_job(
                page=MagicMock(),
                job={"title": "AI Engineer", "company": "Acme", "external_url": "https://careers.acme.com/apply"},
                answer_bank={},
                profile={},
                send=True,
                config={"direct_career_apply": True, "enable_career_cache": False},
                drivers={},
                cache_path="unused.json",
            )
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(result["ats"], "custom")
        mock_generic.assert_called_once()

    def test_unsupported_ats_returns_skip(self) -> None:
        from unittest.mock import MagicMock

        result = engine.apply_direct_job(
            page=MagicMock(),
            job={"title": "AI Engineer", "company": "Acme", "external_url": "https://acme.wd1.myworkdayjobs.com/Careers/job/123"},
            answer_bank={},
            profile={},
            send=True,
            config={"direct_career_apply": True, "enable_career_cache": False},
            drivers={},
            cache_path="unused.json",
        )
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "unsupported_ats_workday")

    def test_no_target_returns_skip(self) -> None:
        from unittest.mock import MagicMock

        result = engine.apply_direct_job(
            page=MagicMock(),
            job={"title": "AI Engineer", "company": "Acme"},
            answer_bank={},
            profile={},
            send=True,
            config={"direct_career_apply": True, "enable_career_cache": False, "allow_portal_fallback": False},
            drivers={},
            cache_path="unused.json",
        )
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "career_target_not_found")

    def test_config_env_override_and_defaults(self) -> None:
        cfg = engine.load_direct_config(config={"direct_career": {"career_search_timeout": 12, "direct_career_apply": True}})
        self.assertEqual(cfg["career_search_timeout"], 12)
        self.assertTrue(cfg["prefer_direct_application"])
        with patch.dict("os.environ", {"DIRECT_CAREER_APPLY": "0", "CAREER_SEARCH_TIMEOUT": "5"}):
            cfg2 = engine.load_direct_config(config={"direct_career": {}})
        self.assertFalse(cfg2["direct_career_apply"])
        self.assertEqual(cfg2["career_search_timeout"], 5)


class TestStatuses(unittest.TestCase):
    def test_ledger_status_mapping(self) -> None:
        self.assertEqual(statuses.to_ledger_status(statuses.APPLIED_DIRECT), "submitted")
        self.assertEqual(statuses.to_ledger_status(statuses.NEEDS_REVIEW), "needs_review")
        self.assertEqual(statuses.to_ledger_status(statuses.SUBMISSION_UNCERTAIN), "submission_unknown")
        self.assertEqual(statuses.to_ledger_status(statuses.BLOCKED), "blocked")
        self.assertEqual(statuses.to_ledger_status(statuses.FAILED), "failed")

    def test_vocab_status_derivation(self) -> None:
        self.assertEqual(statuses.to_vocab_status({"status": "submitted", "application_method": "direct"}), statuses.APPLIED_DIRECT)
        self.assertEqual(statuses.to_vocab_status({"status": "submitted", "application_method": "portal"}), statuses.APPLIED_PORTAL)
        self.assertEqual(statuses.to_vocab_status({"status": "skipped", "reason": "expired_posting"}), statuses.EXPIRED)
        self.assertEqual(statuses.to_vocab_status({"status": "skipped", "reason": "company_already_applied"}), statuses.ALREADY_APPLIED)


class TestGenericFormConfirmation(unittest.TestCase):
    def test_stale_confirmation_text_before_submit_is_not_counted_submitted(self) -> None:
        from unittest.mock import MagicMock, patch
        from core.direct import generic

        page = MagicMock()
        page.url = "https://careers.acme.com/apply"
        body_loc = MagicMock()
        body_loc.inner_text.return_value = "Thank you for applying with Acme! Complete your application below."
        page.locator.return_value = body_loc
        page.evaluate.return_value = "Thank you for applying with Acme! Complete your application below."
        submit_btn = MagicMock()

        with patch.object(generic, "is_visible_captcha", return_value=False), \
                patch.object(generic, "dismiss_cookie_banner"), \
                patch.object(generic, "fill_form_fields", return_value=(True, 2, "")), \
                patch.object(generic, "find_visible_submit_button", return_value=submit_btn):
            res = generic.apply_generic_form(page, "https://careers.acme.com/apply", {}, {}, send=True)

        self.assertEqual(res["status"], "needs_review")
        self.assertEqual(res["reason"], "submission_unverified")

    def test_embedded_ats_iframe_is_navigated_before_form_fill(self) -> None:
        from unittest.mock import MagicMock, patch
        from core.direct import generic

        iframe_loc = MagicMock()
        iframe_loc.count.return_value = 1
        iframe_item = MagicMock()
        iframe_item.get_attribute.return_value = "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=99"
        iframe_loc.nth.return_value = iframe_item

        empty_loc = MagicMock()
        empty_loc.count.return_value = 0

        page = MagicMock()
        page.url = "https://careers.acme.com/apply"
        page.locator.side_effect = lambda sel: iframe_loc if sel == "iframe[src]" else empty_loc
        submit_btn = MagicMock()

        with patch.object(generic, "is_visible_captcha", return_value=False), \
                patch.object(generic, "dismiss_cookie_banner"), \
                patch.object(generic, "fill_form_fields", return_value=(True, 3, "")), \
                patch.object(generic, "find_visible_submit_button", side_effect=[None, None, submit_btn]):
            res = generic.apply_generic_form(page, "https://careers.acme.com/apply", {}, {}, send=False)

        self.assertEqual(res["status"], "dry_run")
        visited = [call.args[0] for call in page.goto.call_args_list]
        self.assertIn("https://job-boards.greenhouse.io/embed/job_app?for=acme&token=99", visited)


class TestRemoteBoardDomains(unittest.TestCase):
    def test_remote_board_domains_classified(self) -> None:
        from scripts.ops import direct_apply_pass

        self.assertIn("remoteok.com", direct_apply_pass._REMOTE_BOARD_DOMAINS)
        self.assertIn("remotive.com", direct_apply_pass._REMOTE_BOARD_DOMAINS)
        self.assertTrue(any(d in "https://www.arbeitnow.co.uk/jobs/1" for d in direct_apply_pass._REMOTE_BOARD_DOMAINS))
        self.assertTrue(any(d in "https://www.arbeitnow.nl/jobs/1" for d in direct_apply_pass._REMOTE_BOARD_DOMAINS))

    def test_recruitee_entry_tab_selector_present(self) -> None:
        from core.direct import generic

        self.assertIn('[data-testid="header-tab-apply-button"]', generic._ENTRY_SELECTORS)
        self.assertIn('[data-cy="apply-button-nav"]', generic._ENTRY_SELECTORS)


if __name__ == "__main__":
    unittest.main()
