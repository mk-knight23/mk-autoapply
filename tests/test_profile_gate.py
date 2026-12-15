"""Tests for the profile-first subsystem: payload, adapters registry, gate, CLI flags."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.profile import adapters as profile_adapters
from core.profile import gate
from core.profile.base import ProfileStatus
from core.profile.payload import build_payload


class TestProfilePayload(unittest.TestCase):
    def test_build_payload_from_profile_and_answers(self) -> None:
        profile = {
            "firstName": "Kazi",
            "lastName": "Musharraf",
            "fullName": "Kazi Musharraf",
            "headline": "Applied AI Engineer",
            "email": "a@b.co",
            "phone": "+1 407-537-0672",
            "city": "Remote",
            "country": "India",
            "yearsOfExperience": "3",
            "website": "https://mkazi.live/",
            "linkedin": "https://linkedin.com/in/x",
            "github": "https://github.com/x",
            "degree": "B.Tech CSE",
            "college": "M.S. Bidve",
            "graduationYear": "2022",
        }
        answers = {"What programming languages do you know?": "Python (expert), SQL (advanced), Python"}
        payload = build_payload(profile, answers)
        self.assertEqual(payload["first_name"], "Kazi")
        self.assertEqual(payload["last_name"], "Musharraf")
        self.assertEqual(payload["location"], "India")  # city "Remote" is not a location
        self.assertIn("Applied AI Engineer", payload["bio"])
        self.assertEqual(payload["skills"][:2], ["Python", "SQL"])  # deduped
        self.assertTrue(payload["remote_ok"])
        self.assertEqual(payload["raw_profile"]["firstName"], "Kazi")

    def test_payload_location_prefers_explicit(self) -> None:
        payload = build_payload({"city": "Pune", "country": "India"}, {})
        self.assertEqual(payload["location"], "Pune, India")
        payload2 = build_payload({"location": "Pune, Maharashtra, India", "city": "Pune", "country": "India"}, {})
        self.assertEqual(payload2["location"], "Pune, Maharashtra, India")


class TestAdapterRegistry(unittest.TestCase):
    def test_known_platforms_and_aliases(self) -> None:
        self.assertIsInstance(profile_adapters.get_adapter("ziprecruiter"), profile_adapters.ZipRecruiterProfileAdapter)
        self.assertIsInstance(profile_adapters.get_adapter("wellfound"), profile_adapters.WellfoundProfileAdapter)
        self.assertIsInstance(profile_adapters.get_adapter("indeed"), profile_adapters.IndeedProfileAdapter)
        self.assertIsInstance(profile_adapters.get_adapter("mygreenhouse"), profile_adapters.MyGreenhouseProfileAdapter)
        # Glassdoor / SimplyHired route into the Indeed profile.
        self.assertIsInstance(profile_adapters.get_adapter("glassdoor"), profile_adapters.IndeedProfileAdapter)
        self.assertIsInstance(profile_adapters.get_adapter("simplyhired"), profile_adapters.IndeedProfileAdapter)
        # No profile concept for direct ATS / discovery-only platforms.
        self.assertIsNone(profile_adapters.get_adapter("ats"))
        self.assertIsNone(profile_adapters.get_adapter("hiringcafe"))
        self.assertIn("wellfound", profile_adapters.list_platforms())

    def test_status_ready_semantics(self) -> None:
        self.assertTrue(ProfileStatus("x", "ready").ready())
        self.assertTrue(ProfileStatus("x", "not_applicable").ready())
        for bad in ("incomplete", "needs_login", "blocked", "unsupported", "unverified", "error"):
            self.assertFalse(ProfileStatus("x", bad).ready(), bad)


class _FakeAdapter:
    platform = "wellfound"

    def __init__(self, verify_status: ProfileStatus, populate_result: ProfileStatus | None = None) -> None:
        self.verify_status = verify_status
        self.populate_result = populate_result
        self.populate_calls = 0

    def verify(self, page, payload):
        return self.verify_status

    def populate(self, page, payload, answers=None, send=False):
        self.populate_calls += 1
        if isinstance(self.populate_result, Exception):
            raise self.populate_result
        # Simulate persistence: a saved populate is visible to the re-verify call.
        if self.populate_result is not None and self.populate_result.saved:
            self.verify_status = ProfileStatus(
                self.platform, self.populate_result.status, missing=list(self.populate_result.missing)
            )
        return self.populate_result


@contextmanager
def _fake_context(**_kwargs):
    yield object(), object()


class TestProfileGate(unittest.TestCase):
    def _run(self, adapter, *, send=False, allow_populate=True, status_path=None):
        return gate.ensure_platform_profile(
            "wellfound",
            profile={"fullName": "Kazi Musharraf"},
            answers={},
            send=send,
            allow_populate=allow_populate,
            adapters={"wellfound": adapter},
            context_factory=_fake_context,
            status_path=str(status_path),
        )

    def test_ready_profile_passes_and_is_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            status_path = Path(tmp) / "profile_status.json"
            st = self._run(_FakeAdapter(ProfileStatus("wellfound", "ready", missing=[])), status_path=status_path)
            self.assertTrue(st.ready())
            recorded = json.loads(status_path.read_text(encoding="utf-8"))
            self.assertEqual(recorded["wellfound"]["status"], "ready")

    def test_incomplete_profile_is_populated_when_saved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            status_path = Path(tmp) / "profile_status.json"
            incomplete = ProfileStatus("wellfound", "incomplete", missing=["bio", "website"])
            populated = ProfileStatus("wellfound", "ready", filled=["bio", "website"], saved=True)
            adapter = _FakeAdapter(incomplete, populated)
            st = self._run(adapter, send=True, status_path=status_path)
            self.assertTrue(st.ready())
            self.assertEqual(adapter.populate_calls, 1)
            self.assertTrue(st.saved)
            self.assertEqual(json.loads(status_path.read_text(encoding="utf-8"))["wellfound"]["status"], "ready")

    def test_dry_run_fill_is_not_reported_ready(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            status_path = Path(tmp) / "profile_status.json"
            incomplete = ProfileStatus("wellfound", "incomplete", missing=["bio"])
            # populate filled the form but did not save (send=False)
            unsaved = ProfileStatus("wellfound", "ready", filled=["bio"], saved=False)
            st = self._run(_FakeAdapter(incomplete, unsaved), send=False, status_path=status_path)
            self.assertFalse(st.ready())
            self.assertEqual(st.status, "incomplete")
            self.assertTrue(any("dry-run" in n for n in st.notes))

    def test_verify_only_does_not_populate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            status_path = Path(tmp) / "profile_status.json"
            adapter = _FakeAdapter(ProfileStatus("wellfound", "incomplete", missing=["bio"]), ProfileStatus("wellfound", "ready"))
            st = self._run(adapter, allow_populate=False, status_path=status_path)
            self.assertEqual(adapter.populate_calls, 0)
            self.assertFalse(st.ready())

    def test_needs_login_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            st = self._run(
                _FakeAdapter(ProfileStatus("wellfound", "needs_login", notes=["signed out"])),
                status_path=Path(tmp) / "s.json",
            )
            self.assertFalse(st.ready())
            self.assertEqual(st.status, "needs_login")

    def test_adapter_exception_becomes_error_not_crash(self) -> None:
        class _Boom:
            platform = "wellfound"

            def verify(self, page, payload):
                raise RuntimeError("browser gone")

        with tempfile.TemporaryDirectory() as tmp:
            st = gate.ensure_platform_profile(
                "wellfound",
                adapters={"wellfound": _Boom()},
                context_factory=_fake_context,
                status_path=str(Path(tmp) / "s.json"),
            )
            self.assertEqual(st.status, "error")
            self.assertFalse(st.ready())

    def test_fingerprint_detects_changed_profile_facts(self) -> None:
        from core.profile.payload import fingerprint

        a = build_payload({"fullName": "Kazi", "github": "https://github.com/a"}, {})
        b = build_payload({"fullName": "Kazi", "github": "https://github.com/b"}, {})
        self.assertNotEqual(fingerprint(a), fingerprint(b))
        self.assertEqual(fingerprint(a), fingerprint(dict(a)))

    def test_upgrade_runs_when_profile_facts_change(self) -> None:
        """Continuous upgrade: a changed profile/answers payload re-populates even a ready profile."""
        with tempfile.TemporaryDirectory() as tmp:
            status_path = Path(tmp) / "profile_status.json"
            adapter = _FakeAdapter(ProfileStatus("wellfound", "ready"))
            # First pass: ready profile recorded with its fingerprint.
            st = self._run(adapter, status_path=status_path)
            self.assertTrue(st.ready())
            self.assertTrue(st.fingerprint)
            self.assertEqual(adapter.populate_calls, 0)
            # Same facts again: no populate.
            self._run(adapter, status_path=status_path)
            self.assertEqual(adapter.populate_calls, 0)

            # Facts change + --send: populate is invoked as an upgrade, saved, still ready.
            adapter.populate_result = ProfileStatus("wellfound", "ready", filled=["twitter"], saved=True)
            st3 = gate.ensure_platform_profile(
                "wellfound",
                profile={"fullName": "Kazi Musharraf", "twitter": "https://x.com/kazi"},
                answers={},
                send=True,
                adapters={"wellfound": adapter},
                context_factory=_fake_context,
                status_path=str(status_path),
            )
            self.assertEqual(adapter.populate_calls, 1)
            self.assertTrue(st3.ready())
            self.assertEqual(st3.filled, ["twitter"])
            rec = json.loads(status_path.read_text(encoding="utf-8"))["wellfound"]
            self.assertEqual(rec["fingerprint"], st3.fingerprint)

    def test_changed_facts_dry_run_notes_pending_upgrade(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            status_path = Path(tmp) / "profile_status.json"
            adapter = _FakeAdapter(ProfileStatus("wellfound", "ready"))
            self._run(adapter, status_path=status_path)
            st = gate.ensure_platform_profile(
                "wellfound",
                profile={"fullName": "Kazi Musharraf", "twitter": "https://x.com/kazi"},
                answers={},
                send=False,
                adapters={"wellfound": adapter},
                context_factory=_fake_context,
                status_path=str(status_path),
            )
            self.assertEqual(adapter.populate_calls, 0)
            self.assertTrue(st.ready())
            self.assertTrue(any("facts changed" in n for n in st.notes))

    def test_platform_without_profile_is_not_applicable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            st = gate.ensure_platform_profile("ats", status_path=str(Path(tmp) / "s.json"))
            self.assertEqual(st.status, "not_applicable")
            self.assertTrue(st.ready())

    def test_ensure_platforms_for_run_covers_each(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(gate, "record_status", lambda st, path=None: None):
                res = gate.ensure_platforms_for_run(
                    ["wellfound", "ats"],
                    adapters={"wellfound": _FakeAdapter(ProfileStatus("wellfound", "ready"))},
                    context_factory=_fake_context,
                    status_path=str(Path(tmp) / "s.json"),
                )
            self.assertEqual(set(res), {"wellfound", "ats"})
            self.assertTrue(res["wellfound"].ready())
            self.assertEqual(res["ats"].status, "not_applicable")


class TestRunCliFlags(unittest.TestCase):
    def test_profile_flags_parse(self) -> None:
        from scripts import run as run_mod

        with patch.object(sys, "argv", ["run.py", "--platform", "ziprecruiter", "--send", "--profile-only"]):
            args = run_mod.parse_args()
        self.assertTrue(args.profile_only)
        self.assertFalse(args.skip_profile_check)

        with patch.object(sys, "argv", ["run.py", "--platform", "ats", "--skip-profile-check"]):
            args2 = run_mod.parse_args()
        self.assertTrue(args2.skip_profile_check)
        self.assertEqual(args2.platforms, ["ats"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
