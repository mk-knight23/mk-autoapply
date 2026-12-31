"""Regression tests for Defect A (MyGreenhouse setup_profile) and Defect B (profile_setup CLI)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.candidates import CandidateRegistry
from core.platforms.mygreenhouse import driver as mg_driver
from core.profile.base import ProfileStatus
from scripts.ops import profile_setup

OWNER_LEAK_STRINGS = (
    "Independent AI & Digital Solutions",
    "Independent AI Engineer & Product Builder",
    "LangGraph",
    "Next.js",
    "$100,000+",
    "Applied AI Engineer",
    "Machine Learning Engineer",
    "AI Engineer",
    "I am not a protected veteran",
    "No, I do not have a disability",
)


class _RecordingLocator:
    """Minimal Playwright-like Locator stub that records filled values and modal triggers."""

    def __init__(self, page: "_RecordingPage", selector: str) -> None:
        self._page = page
        self._selector = selector
        self._checked = False

    @property
    def first(self) -> "_RecordingLocator":
        return self

    @property
    def last(self) -> "_RecordingLocator":
        return self

    def nth(self, _idx: int) -> "_RecordingLocator":
        return self

    def count(self) -> int:
        if self._selector.startswith('[role="dialog"]'):
            return 1 if self._page.open_dialog else 0
        if self._selector == 'input[id^="react-select-"]':
            return 5
        if "applications" in self._selector or "profile" in self._selector:
            return 1
        if "Sign in" in self._selector or "Create account" in self._selector:
            return 0
        return 1

    def is_visible(self) -> bool:
        return True

    def is_enabled(self) -> bool:
        return True

    def is_checked(self) -> bool:
        return self._checked

    def check(self, **_kwargs) -> None:
        self._checked = True
        self._page.checked_selectors.append(self._selector)

    def scroll_into_view_if_needed(self) -> None:
        return None

    def inner_text(self) -> str:
        if self._selector == "body":
            return self._page.body_text
        if self._selector == 'button[aria-label="Selected country"]':
            return "United States"
        return ""

    def evaluate(self, expr: str) -> str:
        if "label" in expr:
            return self._page.next_eeo_label
        return ""

    def click(self, **_kwargs) -> None:
        self._page.clicked.append(self._selector)
        if self._selector.startswith('button[aria-label="Edit '):
            self._page.opened_modals.append(self._selector)
            self._page.open_dialog = True
        elif 'button:has-text("Save")' in self._selector:
            self._page.open_dialog = False

    def fill(self, value: str) -> None:
        self._page.filled.append((self._selector, value))

    def set_input_files(self, path: str) -> None:
        self._page.uploaded_files.append(path)

    def locator(self, sel: str) -> "_RecordingLocator":
        return _RecordingLocator(self._page, sel)


class _RecordingPage:
    def __init__(self, body_text: str = "Home Profile Applications") -> None:
        self.url = "https://my.greenhouse.io/profile"
        self.body_text = body_text
        self.open_dialog = False
        self.opened_modals: list[str] = []
        self.filled: list[tuple[str, str]] = []
        self.uploaded_files: list[str] = []
        self.checked_selectors: list[str] = []
        self.clicked: list[str] = []
        self.next_eeo_label = ""
        self.keyboard = MagicMock()

    def goto(self, url: str, **_kwargs) -> None:
        self.url = url

    def wait_for_timeout(self, _ms: int) -> None:
        return None

    def locator(self, sel: str) -> _RecordingLocator:
        return _RecordingLocator(self, sel)


class TestMyGreenhouseSetupProfileIsolation(unittest.TestCase):
    def test_non_owner_minimal_profile_never_emits_owner_defaults(self) -> None:
        page = _RecordingPage()
        profile = {
            "candidateId": "MK-0002",
            "isOwner": False,
            "firstName": "Amina",
            "lastName": "Patel",
            "phone": "+1 312-555-0199",
            "city": "Chicago",
            "state": "IL",
            "country": "United States",
            "bio": "Cloud identity and M365 systems engineer.",
            "skills": ["Microsoft 365", "Entra ID", "PowerShell"],
        }
        with patch.object(mg_driver, "is_blocked", return_value=False), \
             patch.object(mg_driver, "is_logged_in", return_value=True), \
             patch.object(mg_driver, "_fill_react_select", return_value=True) as react_mock:
            res = mg_driver.setup_profile(page, profile)

        self.assertTrue(res["ok"])
        self.assertIn("contact_info", res["updated"])
        self.assertIn("about_you", res["updated"])
        self.assertIn("skills", res["updated"])
        for missing_sec in ("resume", "employment", "online_profiles", "work_preferences", "voluntary_self_identification"):
            self.assertIn(missing_sec, res["skipped"])

        all_emitted = [val for _, val in page.filled] + [call.args[3] for call in react_mock.call_args_list]
        joined = "\n".join(all_emitted)
        for forbidden in OWNER_LEAK_STRINGS:
            self.assertNotIn(forbidden, joined)
        self.assertIn("Amina", joined)
        self.assertIn("Microsoft 365", joined)
        self.assertEqual(page.uploaded_files, [])
        self.assertFalse(any("Employment" in m or "Work preferences" in m or "Voluntary" in m for m in page.opened_modals))

    def test_non_owner_empty_profile_fails_closed_before_modal_edits(self) -> None:
        page = _RecordingPage()
        with patch.object(mg_driver, "is_blocked", return_value=False), \
             patch.object(mg_driver, "is_logged_in", return_value=True):
            res = mg_driver.setup_profile(page, {"candidateId": "MK-0002", "isOwner": False})

        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "missing_candidate_profile")
        self.assertEqual(page.opened_modals, [])
        self.assertEqual(page.filled, [])
        self.assertEqual(page.uploaded_files, [])

    def test_unidentified_profile_also_fails_closed_without_owner_defaults(self) -> None:
        page = _RecordingPage()
        with patch.object(mg_driver, "is_blocked", return_value=False), \
             patch.object(mg_driver, "is_logged_in", return_value=True), \
             patch.object(mg_driver, "_fill_react_select", return_value=True) as react_mock:
            res = mg_driver.setup_profile(page, {"firstName": "Jordan", "lastName": "Lee"})

        self.assertTrue(res["ok"])
        self.assertEqual(res["updated"], ["contact_info"])
        all_emitted = [val for _, val in page.filled] + [call.args[3] for call in react_mock.call_args_list]
        joined = "\n".join(all_emitted)
        for forbidden in OWNER_LEAK_STRINGS:
            self.assertNotIn(forbidden, joined)

    def test_non_owner_never_falls_back_to_repo_root_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "resume.pdf").write_bytes(b"%PDF-1.4\n% owner resume\n")
            with patch.object(mg_driver, "is_blocked", return_value=False), \
                 patch.object(mg_driver, "is_logged_in", return_value=True), \
                 patch("pathlib.Path.resolve", autospec=True, side_effect=lambda self_p: Path(str(self_p)) if str(self_p) != "./resume.pdf" else (root / "resume.pdf")):
                sections = mg_driver._resolve_mygreenhouse_profile_sections(
                    {"candidateId": "MK-0002", "isOwner": False, "firstName": "Sam"},
                    resume_path="",
                )
        self.assertEqual(sections["resume"], "")

    def test_non_owner_uses_only_candidate_supplied_employment_and_preferences(self) -> None:
        page = _RecordingPage()
        profile = {
            "candidateId": "MK-0002",
            "isOwner": False,
            "firstName": "Sam",
            "lastName": "Rivera",
            "currentCompany": "Contoso Cloud Services",
            "currentTitle": "M365 Identity Engineer",
            "startMonth": "March",
            "startYear": "2023",
            "currentSummary": "Administered Entra ID, Intune, and Conditional Access.",
            "minimumSalary": "$75,000+",
            "workType": "Hybrid",
            "employmentType": "Full time",
            "languages": ["English", "Spanish"],
            "targetRoles": ["Cloud Support Engineer", "M365 Administrator"],
            "openToRelocation": False,
            "eeo": {"gender": "Female", "hispanic": "Yes"},
        }
        page.next_eeo_label = "gender"
        with patch.object(mg_driver, "is_blocked", return_value=False), \
             patch.object(mg_driver, "is_logged_in", return_value=True), \
             patch.object(mg_driver, "_fill_react_select", return_value=True) as react_mock:
            res = mg_driver.setup_profile(page, profile)

        self.assertTrue(res["ok"])
        self.assertIn("employment", res["updated"])
        self.assertIn("work_preferences", res["updated"])
        self.assertIn("voluntary_self_identification", res["updated"])
        all_emitted = [val for _, val in page.filled] + [call.args[3] for call in react_mock.call_args_list]
        joined = "\n".join(all_emitted)
        for forbidden in OWNER_LEAK_STRINGS:
            self.assertNotIn(forbidden, joined)
        self.assertIn("Contoso Cloud Services", joined)
        self.assertIn("M365 Identity Engineer", joined)
        self.assertIn("$75,000+", joined)
        self.assertIn("Cloud Support Engineer", joined)
        self.assertIn("Female", joined)
        self.assertEqual(page.checked_selectors, ['input[type="checkbox"][name*="isCurrentRole"]'])

    def test_verified_owner_profile_retains_owner_defaults(self) -> None:
        sections = mg_driver._resolve_mygreenhouse_profile_sections(
            {"candidateId": "MK-0001", "isOwner": True, "firstName": "Kazi"}
        )
        self.assertTrue(sections["is_owner"])
        self.assertEqual(sections["employment"]["company"], "Independent AI & Digital Solutions")
        self.assertEqual(sections["work_prefs"]["min_salary"], "$100,000+")
        self.assertIn("AI Engineer", sections["work_prefs"]["desired_titles"])
        self.assertIn("LangGraph", sections["skills"])


class TestProfileSetupCandidateIsolation(unittest.TestCase):
    def test_missing_candidate_flag_refuses_silent_owner_fallback(self) -> None:
        argv = ["profile_setup.py", "--platform", "wellfound"]
        with patch.object(profile_setup.sys, "argv", argv), \
             patch.object(profile_setup, "ensure_platform_profile") as gate_mock:
            with self.assertRaises(SystemExit) as cm:
                profile_setup.main()
        self.assertEqual(cm.exception.code, 2)
        gate_mock.assert_not_called()

    def test_unregistered_non_owner_candidate_fails_closed_without_owner_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            reg = CandidateRegistry(data_dir=data_dir, repo_root=root)
            reg.create_candidate(full_name="Owner User", candidate_id="MK-0001", is_owner=True)
            # Plant repo-root profile.json to prove it is never read for an unregistered MK-0002.
            (root / "profile.json").write_text(json.dumps({"firstName": "OwnerLeak"}), encoding="utf-8")

            argv = [
                "profile_setup.py",
                "--candidate", "MK-0002",
                "--data-dir", str(data_dir),
                "--platform", "wellfound",
            ]
            with patch.object(profile_setup, "ROOT_DIR", root), \
                 patch.object(profile_setup.sys, "argv", argv), \
                 patch.object(profile_setup, "ensure_platform_profile") as gate_mock:
                rc = profile_setup.main()
        self.assertEqual(rc, 2)
        gate_mock.assert_not_called()

    def test_registered_non_owner_uses_only_isolated_candidate_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            reg = CandidateRegistry(data_dir=data_dir, repo_root=root)
            reg.create_candidate(
                full_name="Owner User",
                candidate_id="MK-0001",
                is_owner=True,
                profile={"firstName": "Owner", "lastName": "Secret"},
            )
            reg.create_candidate(
                full_name="Candidate Two",
                candidate_id="MK-0002",
                profile={"firstName": "CandTwo", "lastName": "Isolated", "skills": ["Python"]},
                answers={"Why us?": "Candidate two answer"},
            )
            ctx2 = reg.get_context("MK-0002")

            # Plant repo-root owner files that must NEVER be loaded for MK-0002.
            (root / "profile.json").write_text(json.dumps({"firstName": "OwnerLeak"}), encoding="utf-8")
            (root / "answers.json").write_text(json.dumps({"Why us?": "OwnerLeakAnswer"}), encoding="utf-8")

            seen_calls: list[dict] = []

            def _fake_ensure(plat, **kwargs):
                seen_calls.append({"plat": plat, **kwargs})
                return ProfileStatus(plat, "ready")

            argv = [
                "profile_setup.py",
                "--candidate", "MK-0002",
                "--data-dir", str(data_dir),
                "--platform", "mygreenhouse",
                "--send",
            ]
            with patch.object(profile_setup, "ROOT_DIR", root), \
                 patch.object(profile_setup.sys, "argv", argv), \
                 patch.object(profile_setup, "ensure_platform_profile", side_effect=_fake_ensure):
                rc = profile_setup.main()

        self.assertEqual(rc, 0)
        self.assertEqual(len(seen_calls), 1)
        call = seen_calls[0]
        self.assertEqual(call["plat"], "mygreenhouse")
        self.assertEqual(call["profile"]["candidateId"], "MK-0002")
        self.assertFalse(call["profile"]["isOwner"])
        self.assertEqual(call["profile"]["firstName"], "CandTwo")
        self.assertNotEqual(call["profile"]["firstName"], "OwnerLeak")
        self.assertEqual(call["answers"], {"Why us?": "Candidate two answer"})
        self.assertEqual(Path(call["profile_dir"]).resolve(), ctx2.browser_data_dir.resolve())
        self.assertEqual(call["port"], ctx2.cdp_port)
        self.assertNotEqual(call["port"], 9222)
        self.assertEqual(Path(call["status_path"]).resolve(), (ctx2.logs_dir / "profile_status.json").resolve())

    def test_non_owner_rejects_cross_workspace_profile_dir_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            reg = CandidateRegistry(data_dir=data_dir, repo_root=root)
            reg.create_candidate(full_name="Candidate Two", candidate_id="MK-0002")

            argv = [
                "profile_setup.py",
                "--candidate", "MK-0002",
                "--data-dir", str(data_dir),
                "--platform", "wellfound",
                "--profile-dir", str(root / "user_data"),
            ]
            with patch.object(profile_setup, "ROOT_DIR", root), \
                 patch.object(profile_setup.sys, "argv", argv), \
                 patch.object(profile_setup, "ensure_platform_profile") as gate_mock:
                rc = profile_setup.main()
        self.assertEqual(rc, 2)
        gate_mock.assert_not_called()

    def test_stopped_or_revoked_candidate_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            reg = CandidateRegistry(data_dir=data_dir, repo_root=root)
            reg.create_candidate(
                full_name="Candidate Two",
                candidate_id="MK-0002",
                authorization={"status": "revoked"},
            )
            argv = [
                "profile_setup.py",
                "--candidate", "MK-0002",
                "--data-dir", str(data_dir),
                "--platform", "wellfound",
            ]
            with patch.object(profile_setup, "ROOT_DIR", root), \
                 patch.object(profile_setup.sys, "argv", argv), \
                 patch.object(profile_setup, "ensure_platform_profile") as gate_mock:
                rc = profile_setup.main()
        self.assertEqual(rc, 2)
        gate_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
