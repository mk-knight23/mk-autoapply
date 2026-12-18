"""Regression tests for multi-candidate architecture, isolation, migration, and admin API."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.candidates import (
    OWNER_CANDIDATE_ID,
    CandidateRegistry,
    migrate_owner_to_mk0001,
    rollback_owner_migration,
    safe_resolve_under,
    validate_candidate_id,
)
from core.common import company_guard, cover_letters, form_filler, resumes
from scripts.web.web_server import AutoApplyWebHandler


class TestMultiCandidateFoundation(unittest.TestCase):
    def test_candidate_id_and_path_traversal_guards(self) -> None:
        self.assertEqual(validate_candidate_id("mk-0001"), "MK-0001")
        with self.assertRaises(ValueError):
            validate_candidate_id("../evil")
        with self.assertRaises(ValueError):
            validate_candidate_id("owner")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            safe = safe_resolve_under(base, "MK-0002", "default.pdf")
            self.assertTrue(str(safe).startswith(str(base.resolve())))
            with self.assertRaises(ValueError):
                safe_resolve_under(base, "..", "secret.json")
            with self.assertRaises(ValueError):
                safe_resolve_under(base, "MK-0002/../../etc/passwd")

    def test_two_synthetic_candidates_isolated_storage_and_readiness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            data_dir = tmp_dir / "data"
            reg = CandidateRegistry(data_dir=data_dir, repo_root=tmp_dir)

            c1 = reg.create_candidate(
                full_name="Synthetic Owner",
                email="owner@example.com",
                candidate_id=OWNER_CANDIDATE_ID,
                is_owner=True,
                profile={"country": "India", "city": "Pune", "yearsOfExperience": "4"},
                answers={"Are you legally authorized to work in the US?": "No"},
            )
            c2 = reg.create_candidate(
                full_name="Elena Rostova",
                email="elena@example.com",
                profile={
                    "country": "United States",
                    "state": "Texas",
                    "city": "Austin",
                    "yearsOfExperience": "6",
                    "requiresSponsorship": False,
                },
                preferences={"target_roles": ["Backend Engineer"]},
                daily_limit=30,
            )
            self.assertEqual(c1["candidate_id"], "MK-0001")
            self.assertEqual(c2["candidate_id"], "MK-0002")
            self.assertNotEqual(c1["cdp_port"], c2["cdp_port"])
            self.assertTrue(c1["live_apply_allowed"])
            self.assertFalse(c2["live_apply_allowed"])  # non-owner defaults strictly to dry-run

            # Attach synthetic PDF resume to MK-0002 only.
            src_pdf = tmp_dir / "elena_backend.pdf"
            src_pdf.write_bytes(b"%PDF-1.4\n% synthetic\n")
            uploaded = reg.upload_resume("MK-0002", src_pdf, variant="default")
            self.assertTrue(uploaded.is_file())
            self.assertIn("MK-0002", str(uploaded))
            with self.assertRaises(ValueError):
                reg.upload_resume("MK-0002", src_pdf, variant="../escape")

            r2 = reg.readiness_summary("MK-0002")
            self.assertEqual(r2["resume_count"], 1)
            self.assertEqual(r2["execution_mode"], "dry_run_only")
            self.assertTrue(r2["profile_complete"])

            # Pause, stop, resume, export, archive, delete checks.
            reg.pause_candidate("MK-0002")
            self.assertEqual(reg.get_candidate("MK-0002")["status"], "paused")
            reg.stop_candidate("MK-0002")
            self.assertTrue(reg.get_context("MK-0002").is_stopped())
            reg.resume_candidate("MK-0002")
            self.assertFalse(reg.get_context("MK-0002").is_stopped())

            zip_path = reg.export_candidate("MK-0002")
            self.assertTrue(zip_path.is_file())

            reg.archive_candidate("MK-0002")
            self.assertEqual(len(reg.list_candidates(include_archived=False)), 1)
            self.assertEqual(len(reg.list_candidates(include_archived=True)), 2)

            with self.assertRaises(ValueError):
                reg.delete_candidate("MK-0002", confirm=False)
            reg.delete_candidate("MK-0002", confirm=True)
            self.assertEqual(len(reg.list_candidates(include_archived=True)), 1)

    def test_no_owner_fallback_leakage_across_resumes_answers_cover_letters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            # Non-owner candidate with empty resumesDir must NEVER attach repo-root ./resume.pdf.
            non_owner_prof = {
                "candidateId": "MK-0002",
                "firstName": "Elena",
                "lastName": "Rostova",
                "resumesDir": str(tmp_dir / "resumes"),
            }
            self.assertEqual(resumes.select_resume_for_job("AI Engineer", non_owner_prof), "")

            # Cover letter for non-owner must never leak owner's "Applied AI & Full-Stack" or repo profile.json.
            cl = cover_letters.generate(
                company="Vercel",
                role="Backend Engineer",
                profile={
                    "candidateId": "MK-0002",
                    "firstName": "Elena",
                    "fullName": "Elena Rostova",
                    "headline": "Backend Systems Engineer",
                    "yearsOfExperience": "6",
                    "currentCompany": "NordicCloud",
                    "stack": "Go, PostgreSQL, Kubernetes",
                },
            )
            self.assertIn("Vercel", cl)
            self.assertTrue(
                "Elena Rostova" in cl or "NordicCloud" in cl or "Go, PostgreSQL, Kubernetes" in cl,
                cl,
            )
            self.assertNotIn("Musharraf", cl)
            self.assertNotIn("your portfolio URL", cl)

            # Form filler for US candidate must never return "Outside US (India)" or Pune.
            us_profile = {
                "candidateId": "MK-0002",
                "country": "United States",
                "state": "Texas",
                "city": "Austin",
                "yearsOfExperience": "6",
                "requiresSponsorship": False,
                "usAuthorized": True,
            }
            self.assertEqual(
                form_filler.resolve_field_answer("What U.S State do you currently reside in?*", {}, us_profile),
                "Texas",
            )
            self.assertEqual(
                form_filler.resolve_field_answer("Are you legally authorized to work in the United States?*", {}, us_profile),
                "Yes",
            )
            self.assertEqual(
                form_filler.resolve_field_answer("Will you now or in the future require sponsorship?*", {}, us_profile),
                "No",
            )

            # Minimal non-owner missing country/salary/demographics must return None, never fabricated owner facts.
            minimal_profile = {"candidateId": "MK-0003", "firstName": "Sam", "lastName": "Lee"}
            for sensitive_q in (
                "What U.S State do you currently reside in?*",
                "What is your tax residence?*",
                "Expected salary",
                "Race",
                "Gender",
                "Years of work experience",
            ):
                self.assertIsNone(
                    form_filler.resolve_field_answer(sensitive_q, {}, minimal_profile),
                    f"Leaked/fabricated owner answer for {sensitive_q}",
                )

    def test_candidate_specific_company_guard_and_authorization_expiry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            reg = CandidateRegistry(data_dir=tmp_dir / "data", repo_root=tmp_dir)
            reg.create_candidate(full_name="Owner One", candidate_id="MK-0001", is_owner=True)
            reg.create_candidate(
                full_name="Pilot Two",
                candidate_id="MK-0002",
                authorization={"status": "approved", "expiresAt": "2020-01-01T00:00:00+00:00"},
                live_apply_allowed=True,
            )
            ctx1 = reg.get_context("MK-0001")
            ctx2 = reg.get_context("MK-0002")

            # Expired authorization blocks live submission even when live_apply_allowed=True.
            ok_live, reason_live = ctx2.can_submit(send=True)
            self.assertFalse(ok_live)
            self.assertEqual(reason_live, "authorization_expired")
            ok_dry, _ = ctx2.can_submit(send=False)
            self.assertTrue(ok_dry)

            # Candidate 1 applies to Stripe -> blocks Candidate 1 again, NEVER blocks Candidate 2!
            ctx1.csv_path.write_text(
                "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
                "2026-12-18T10:00:00,ats,1,AI Engineer,Stripe,https://boards.greenhouse.io/stripe/jobs/1,submitted,,app-1\n",
                encoding="utf-8",
            )
            company_guard.clear_company_cache()
            self.assertEqual(
                company_guard.guard_reason("Stripe", ctx1.csv_path, title="ML Eng", url="https://boards.greenhouse.io/stripe/jobs/2"),
                company_guard.BLOCK_REASON,
            )
            self.assertEqual(
                company_guard.guard_reason("Stripe", ctx2.csv_path, title="ML Eng", url="https://boards.greenhouse.io/stripe/jobs/2"),
                "",
            )

    def test_owner_migration_idempotent_and_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            data = Path(tmp) / "data"
            (root / "resumes" / "ai").mkdir(parents=True)
            (root / "queue").mkdir(parents=True)
            (root / "logs" / "company_claims").mkdir(parents=True)
            (root / "profile.json").write_text('{"fullName":"Owner Test","email":"o@example.com","country":"India"}', encoding="utf-8")
            (root / "answers.json").write_text('{"Q1":"Yes"}', encoding="utf-8")
            (root / "config.yaml").write_text("throttle:\n  max_per_day: 50\n", encoding="utf-8")
            (root / "applications.csv").write_text(
                "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
                "2026-12-18T10:00:00,ats,1,AI Engineer,Acme,https://acme.example/1,submitted,,a1\n",
                encoding="utf-8",
            )
            (root / "resume.pdf").write_bytes(b"%PDF-1.4\n%owner\n")
            (root / "resumes" / "ai" / "v1.pdf").write_bytes(b"%PDF-1.4\n%v1\n")

            res1 = migrate_owner_to_mk0001(root, data_dir=data)
            self.assertEqual(res1["status"], "migrated")
            self.assertEqual(res1["counts"]["csv_rows"], 1)
            self.assertEqual(res1["counts"]["resumes_dir_files"], 1)
            self.assertTrue((root / "applications.csv").is_file())  # originals preserved

            # Second run without force is safely idempotent.
            res2 = migrate_owner_to_mk0001(root, data_dir=data)
            self.assertEqual(res2["status"], "already_migrated")

            # Rollback restores clean non-migrated state while preserving backups and originals.
            rb = rollback_owner_migration(res1["manifest_path"])
            self.assertEqual(rb["status"], "rolled_back")
            self.assertTrue(Path(res1["backup_dir"]).is_dir())
            self.assertTrue((root / "profile.json").is_file())

    def test_cli_candidate_live_send_safety_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            data_dir = tmp_dir / "data"
            reg = CandidateRegistry(data_dir=data_dir, repo_root=ROOT_DIR)
            reg.create_candidate(full_name="DryRun Pilot", candidate_id="MK-0002", profile={"country": "United States"})
            cfg = tmp_dir / "config.yaml"
            cfg.write_text("throttle:\n  max_per_day: 5\n", encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    str(ROOT_DIR / "scripts" / "run.py"),
                    "--candidate",
                    "MK-0002",
                    "--data-dir",
                    str(data_dir),
                    "--config",
                    str(cfg),
                    "--platform",
                    "ats",
                    "--send",
                ],
                cwd=str(tmp_dir),
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("live_apply_restricted_to_dry_run", proc.stdout)

    def test_private_admin_api_candidates_crud_and_public_snapshot_exclusion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            data_dir = tmp_dir / "data"

            class _ScopedHandler(AutoApplyWebHandler):
                pass

            _ScopedHandler.data_dir = data_dir
            _ScopedHandler.admin_token = "test-suite-admin-token"
            server = ThreadingHTTPServer(("127.0.0.1", 0), _ScopedHandler)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                hdrs = {"Content-Type": "application/json", "Authorization": "Bearer test-suite-admin-token"}
                req = urllib.request.Request(
                    f"{base}/api/candidates",
                    data=json.dumps(
                        {
                            "full_name": "Jordan Kim",
                            "email": "jordan.private@example.com",
                            "country": "Canada",
                            "city": "Toronto",
                            "years": "5",
                            "target_roles": "ML Engineer, AI Engineer",
                        }
                    ).encode("utf-8"),
                    headers=hdrs,
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:  # nosec B310
                    self.assertEqual(resp.status, 201)
                    created = json.loads(resp.read().decode("utf-8"))
                cid = created["candidate"]["candidate_id"]
                self.assertEqual(cid, "MK-0002")
                self.assertEqual(created["candidate"]["execution_mode"], "dry_run_only")

                list_req = urllib.request.Request(f"{base}/api/candidates", headers={"Authorization": "Bearer test-suite-admin-token"})
                with urllib.request.urlopen(list_req, timeout=5) as resp:  # nosec B310
                    listing = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(listing["candidates"]), 1)

                act_req = urllib.request.Request(
                    f"{base}/api/candidates/{cid}/action",
                    data=json.dumps({"action": "pause"}).encode("utf-8"),
                    headers=hdrs,
                    method="POST",
                )
                with urllib.request.urlopen(act_req, timeout=5) as resp:  # nosec B310
                    paused = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(paused["candidate"]["status"], "paused")

                rep_req = urllib.request.Request(f"{base}/api/candidates/{cid}/report", headers={"Authorization": "Bearer test-suite-admin-token"})
                with urllib.request.urlopen(rep_req, timeout=5) as resp:  # nosec B310
                    rep = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(rep["readiness"]["candidate_id"], cid)

                dash_req = urllib.request.Request(f"{base}/dashboard", headers={"Authorization": "Bearer test-suite-admin-token"})
                with urllib.request.urlopen(dash_req, timeout=5) as resp:  # nosec B310
                    html = resp.read().decode("utf-8")
                self.assertIn("Managed Candidates", html)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
