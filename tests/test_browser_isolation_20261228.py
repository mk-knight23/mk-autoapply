"""Regression tests for the browser isolation layer (profile registry, session matrix, gates).

Synthetic candidates only — temp dirs, fake ``ps`` text, no real profile or browser is
touched. The one Chrome-launching path is never exercised here (guards raise first).
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from unittest import mock

from core.browser import profile_registry as pr
from core.browser.session_matrix import classify_gmail, classify_portal, profile_completeness
from core.candidates import CandidateRegistry, live_gate
from core.common.browser import resolve_cdp_port


def _fake_ps(entries: list[tuple[int, int, float, str]]) -> str:
    """Build ps text in ``pid=,ppid=,rss=,command=`` order from (pid, ppid, rss_kb, command)."""
    return "\n".join(f"{pid} {ppid} {rss:g} {cmd}" for pid, ppid, rss, cmd in entries)


class ProfileRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self.reg = CandidateRegistry(data_dir=self.data, repo_root=self.root)
        self.store = pr.BrowserProfileRegistry(self.data)
        self.cids = []
        for idx, cid in enumerate(("MK-0002", "MK-0003", "MK-0004", "MK-0005")):
            self.reg.create_candidate(candidate_id=cid, full_name=f"Candidate {cid}", email=f"{cid}@example.com",
                                      profile={"fullName": f"Candidate {cid}", "email": f"{cid}@example.com"},
                                      authorization={"status": "approved"}, daily_limit=5, cdp_port=9223 + idx)
            self.cids.append(cid)
            ws = self.data / "candidates" / cid
            (ws / "browser_data").mkdir(parents=True, exist_ok=True)

    def _rows(self) -> dict[str, dict]:
        self.store.sync(include_legacy_owner=False)
        return {r["candidate_id"]: r for r in self.store.rows()}

    def test_sync_assigns_unique_ports_directories_and_colors(self) -> None:
        rows = self._rows()
        self.assertEqual(sorted(rows), ["MK-0002", "MK-0003", "MK-0004", "MK-0005"])
        self.assertEqual([rows[c]["cdp_port"] for c in sorted(rows)], [9223, 9224, 9225, 9226])
        self.assertEqual(rows["MK-0002"]["profile_color"], "blue")
        self.assertEqual(rows["MK-0005"]["profile_color"], "red")
        dirs = {rows[c]["user_data_directory"] for c in rows}
        self.assertEqual(len(dirs), 4)
        self.assertNotIn(9222, {rows[c]["cdp_port"] for c in rows})

    def test_schema_rejects_duplicate_port_and_directory(self) -> None:
        self._rows()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.upsert("MK-0003", cdp_port=9223)
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.upsert("MK-0003", user_data_directory=self.store.get("MK-0002")["user_data_directory"])

    def test_duplicate_port_flagged_even_if_index_dropped(self) -> None:
        self._rows()
        conn = sqlite3.connect(str(self.store.db_path), isolation_level=None)
        try:
            conn.execute("DROP INDEX idx_browser_profiles_port")
            conn.execute("UPDATE browser_profiles SET cdp_port = 9223 WHERE candidate_id = 'MK-0003'")
        finally:
            conn.close()
        # the unique index would be re-created on connect, so validate against the raw rows
        with mock.patch.object(pr, "ensure_schema", lambda _conn: None):
            findings = self.store.validate_all(ps_text="")
        codes = {f.code for f in findings["MK-0002"]} | {f.code for f in findings["MK-0003"]}
        self.assertIn("duplicate_port", codes)

    def test_non_owner_owner_port_is_a_blocking_finding(self) -> None:
        self._rows()
        with sqlite3.connect(str(self.store.db_path)) as conn:
            conn.execute("UPDATE browser_profiles SET cdp_port = 9222 WHERE candidate_id = 'MK-0002'")
            conn.commit()
        findings = self.store.validate_all(ps_text="")
        self.assertTrue(any(f.code == "non_owner_default_port" and f.blocks for f in findings["MK-0002"]))
        with self.assertRaises(pr.ProfileRegistryError):
            self.store.assert_safe("MK-0002", ps_text="")

    def test_port_assert_helper_refuses_owner_default_for_candidates(self) -> None:
        with self.assertRaises(pr.ProfileRegistryError):
            pr.assert_port_allowed_for_candidate("MK-0002", 9222)
        with self.assertRaises(pr.ProfileRegistryError):
            pr.assert_port_allowed_for_candidate("MK-0002", None)
        pr.assert_port_allowed_for_candidate("MK-0002", 9223)
        pr.assert_port_allowed_for_candidate("MK-0001", 9222)

    def test_resolve_cdp_port_never_falls_back_to_9222_for_candidate(self) -> None:
        saved = {k: os.environ.pop(k, None) for k in ("MK_CDP_PORT", "PORT", "MK_CANDIDATE")}
        try:
            os.environ["MK_CANDIDATE"] = "MK-0002"
            with self.assertRaises(RuntimeError):
                resolve_cdp_port()
            os.environ["MK_CDP_PORT"] = "9224"
            self.assertEqual(resolve_cdp_port(), 9224)
            os.environ.pop("MK_CDP_PORT")
            os.environ["MK_CANDIDATE"] = "MK-0001"
            self.assertEqual(resolve_cdp_port(), 9222)
        finally:
            for key in ("MK_CDP_PORT", "PORT", "MK_CANDIDATE"):
                os.environ.pop(key, None)
            for key, value in saved.items():
                if value is not None:
                    os.environ[key] = value

    def test_ensure_chrome_open_refuses_candidate_profile_on_owner_port(self) -> None:
        from core.common.browser import ensure_chrome_open

        profile = self.data / "candidates" / "MK-0002" / "browser_data"
        with self.assertRaises(RuntimeError) as ctx:
            ensure_chrome_open(profile_dir=str(profile), port=9222)
        self.assertIn("9222", str(ctx.exception))

    def test_symlinked_user_data_directory_is_blocked(self) -> None:
        self._rows()
        real = self.root / "elsewhere"
        real.mkdir()
        link = self.data / "candidates" / "MK-0003" / "browser_data_link"
        link.symlink_to(real)
        self.store.upsert("MK-0003", user_data_directory=str(link))
        findings = self.store.validate_all(ps_text="")
        self.assertTrue(any(f.code == "user_data_symlink" and f.blocks for f in findings["MK-0003"]))

    def test_missing_directory_is_blocked(self) -> None:
        self._rows()
        self.store.upsert("MK-0004", user_data_directory=str(self.root / "nope"))
        findings = self.store.validate_all(ps_text="")
        self.assertTrue(any(f.code == "user_data_dir_missing" and f.blocks for f in findings["MK-0004"]))

    def test_stale_pid_is_reported_not_trusted(self) -> None:
        self._rows()
        self.store.upsert("MK-0002", browser_pid=999999)
        findings = self.store.validate_all(ps_text="")
        codes = [f.code for f in findings["MK-0002"]]
        self.assertIn("pid_stale", codes)
        self.assertFalse(any(f.code == "pid_stale" and f.blocks for f in findings["MK-0002"]))

    def test_port_owned_by_other_profile_is_blocking(self) -> None:
        rows = self._rows()
        other_dir = str(self.root / "some-other-profile")
        ps_text = _fake_ps([(4242, 1, 900_000, f"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome "
                                               f"--user-data-dir={other_dir} --remote-debugging-port=9223")])
        findings = self.store.validate_all(ps_text=ps_text)
        self.assertTrue(any(f.code == "cdp_owned_by_other_profile" and f.blocks for f in findings["MK-0002"]))
        self.assertFalse(any(f.code == "cdp_owned_by_other_profile" for f in findings["MK-0003"]))
        self.assertIn(str(rows["MK-0002"]["user_data_directory"]).split("/")[-1], rows["MK-0002"]["user_data_directory"])

    def test_recorded_pid_mismatch_is_blocking(self) -> None:
        rows = self._rows()
        udd = rows["MK-0002"]["user_data_directory"]
        ps_text = _fake_ps([
            (5000, 1, 800_000, f"Google Chrome --user-data-dir={udd} --remote-debugging-port=9223"),
            (5001, 5000, 300_000, "Google Chrome Helper --type=renderer"),
        ])
        self.store.upsert("MK-0002", browser_pid=os.getpid())  # alive process, but not the Chrome on the port
        findings = self.store.validate_all(ps_text=ps_text)
        self.assertTrue(any(f.code == "pid_process_mismatch" and f.blocks for f in findings["MK-0002"]))

    def test_process_tree_memory_sums_children(self) -> None:
        ps = pr.parse_ps(_fake_ps([
            (100, 1, 500_000, "Google Chrome --user-data-dir=/tmp/x --remote-debugging-port=9333"),
            (101, 100, 250_000, "Google Chrome Helper --type=renderer"),
            (102, 100, 250_000, "Google Chrome Helper --type=gpu-process"),
            (200, 1, 900_000, "Google Chrome Helper --type=renderer"),  # unrelated personal Chrome helper
        ]))
        self.assertAlmostEqual(pr.tree_memory_mb(ps, 100), 976.6, places=1)  # (500000+250000+250000) KB / 1024
        self.assertEqual(sorted(pr.process_tree(ps, 100)), [100, 101, 102])
        self.assertEqual(ps["chrome_by_port"][9333], 100)

    def test_shared_authenticated_account_is_blocking(self) -> None:
        self._rows()
        self.store.record_identity("MK-0002", status="authenticated", account="same@example.com")
        self.store.record_identity("MK-0004", status="authenticated", account="same@example.com")
        findings = self.store.validate_all(ps_text="")
        for cid in ("MK-0002", "MK-0004"):
            self.assertTrue(any(f.code == "shared_authenticated_account" and f.blocks for f in findings[cid]))

    def test_account_mismatch_recorded_blocks_live_gate(self) -> None:
        self._rows()
        self.store.record_identity("MK-0002", status="account_mismatch", account="other@example.com")
        blockers = live_gate.identity_blockers(self.data, "MK-0002")
        self.assertEqual(blockers, ["browser_account_mismatch:other@example.com"])
        self.assertEqual(live_gate.identity_blockers(self.data, "MK-0003"), [])

    def test_execution_lock_is_exclusive_and_reclaims_dead_owner(self) -> None:
        ok, why = self.store.acquire_execution_lock("MK-0002")
        self.assertTrue(ok, why)
        ok2, why2 = self.store.acquire_execution_lock("MK-0002")
        self.assertFalse(ok2)
        self.assertIn("held_by_pid", why2)
        self.assertTrue(self.store.release_execution_lock("MK-0002", only_pid=os.getpid()))
        self.assertFalse(self.store.release_execution_lock("MK-0002"))
        path = self.store.lock_path("MK-0002")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"candidate_id": "MK-0002", "pid": 999999, "purpose": "apply"}), encoding="utf-8")
        ok3, _ = self.store.acquire_execution_lock("MK-0002")
        self.assertTrue(ok3)
        self.store.release_execution_lock("MK-0002")


class SessionMatrixTests(unittest.TestCase):
    def test_gmail_wrong_account_is_detected(self) -> None:
        status, account = classify_gmail(
            "Inbox (1) - other-person@example.com - Example Mail",
            "https://mail.google.com/mail/u/0/#inbox",
            "candidate@example.com",
        )
        self.assertEqual(status, "ACCOUNT_MISMATCH")
        self.assertEqual(account, "other-person@example.com")

    def test_gmail_right_account_is_authenticated(self) -> None:
        status, account = classify_gmail(
            "Inbox - candidate@example.com - Gmail", "https://mail.google.com/mail/u/0/#inbox", "candidate@example.com"
        )
        self.assertEqual((status, account), ("AUTHENTICATED", "candidate@example.com"))

    def test_gmail_signin_redirect_is_login_required(self) -> None:
        status, account = classify_gmail("Sign in - Google Accounts", "https://accounts.google.com/v3/signin/identifier", "x@y.com")
        self.assertEqual((status, account), ("LOGIN_REQUIRED", ""))

    def test_gmail_verification_page(self) -> None:
        status, _ = classify_gmail("2-Step Verification", "https://accounts.google.com/challenge", "x@y.com")
        self.assertEqual(status, "VERIFICATION_REQUIRED")

    def test_portal_classification(self) -> None:
        self.assertEqual(classify_portal("linkedin", "Sign in", "https://www.linkedin.com/login/?x=1"), "LOGIN_REQUIRED")
        self.assertEqual(classify_portal("linkedin", "Feed | LinkedIn", "https://www.linkedin.com/feed/"), "AUTHENTICATED")
        self.assertEqual(classify_portal("indeed", "Sign in | Indeed", "https://www.indeed.com/account/login?x=1"), "LOGIN_REQUIRED")
        self.assertEqual(classify_portal("indeed", "Jobs", "https://www.indeed.com/"), "AUTHENTICATED")

    def test_profile_completeness_flags_draft_and_missing_core_facts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "resumes").mkdir()
            (ws / "resumes" / "default.pdf").write_bytes(b"%PDF-1.4")
            (ws / "profile.json").write_text(json.dumps({
                "fullName": "Draft Person", "email": "d@example.com", "phone": "123",
                "city": "", "country": "India", "draftStatus": "draft",
            }), encoding="utf-8")
            (ws / "answers.json").write_text(json.dumps({"First Name": "Draft"}), encoding="utf-8")
            info = profile_completeness(ws)
            self.assertFalse(info["complete"])
            for missing in ("location", "experience", "education", "skills", "not_draft"):
                self.assertIn(missing, info["missing"])

            (ws / "profile.json").write_text(json.dumps({
                "fullName": "Real Person", "email": "r@example.com", "phone": "123", "city": "Pune", "country": "India",
                "experience": [{"title": "Engineer"}], "education": [{"degree": "BE"}], "skills": ["Python"],
            }), encoding="utf-8")
            self.assertTrue(profile_completeness(ws)["complete"])

    def test_live_gate_blocks_incomplete_profile_and_allows_complete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            (data / "logs" / "browser").mkdir(parents=True, exist_ok=True)
            reg = CandidateRegistry(data_dir=data, repo_root=root)
            for cid in ("MK-0002", "MK-0003"):
                reg.create_candidate(candidate_id=cid, full_name=f"Candidate {cid}", email=f"{cid}@example.com",
                                     profile={"fullName": f"candidate {cid}"}, authorization={"status": "approved"},
                                     cdp_port=9223 if cid == "MK-0002" else 9224, daily_limit=5)
                ws = data / "candidates" / cid
                (ws / "browser_data").mkdir(parents=True, exist_ok=True)
                (ws / "resumes").mkdir(parents=True, exist_ok=True)
                (ws / "resumes" / "default.pdf").write_bytes(b"%PDF-1.4")
                (ws / "answers.json").write_text(json.dumps({"First Name": "X"}), encoding="utf-8")
            # MK-0002 incomplete draft; MK-0003 complete
            (data / "candidates" / "MK-0003" / "profile.json").write_text(json.dumps({
                "fullName": "Complete Candidate", "email": "c@example.com", "phone": "999", "city": "Pune",
                "country": "India", "experience": [{"title": "Engineer"}], "education": [{"degree": "BE"}],
                "skills": ["Cloud"],
            }), encoding="utf-8")
            ctx2 = reg.get_context("MK-0002")
            ctx3 = reg.get_context("MK-0003")
            ok2, reason2 = live_gate.live_gate(data, ctx2)
            ok3, reason3 = live_gate.live_gate(data, ctx3)
            self.assertFalse(ok2)
            self.assertIn("candidate_profile_incomplete", reason2)
            self.assertTrue(ok3, reason3)
            self.assertEqual(live_gate.health_payload(data)["MK-0002"]["live_allowed"], False)
            self.assertEqual(live_gate.health_payload(data)["MK-0003"]["live_allowed"], True)


if __name__ == "__main__":
    unittest.main()
