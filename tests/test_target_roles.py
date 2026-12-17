"""Target-role keyword filter + PAUSE pause/resume sentinel."""

import tempfile
import time
import unittest
from pathlib import Path

from core.common.target_roles import (
    DEFAULT_TARGET_ROLES,
    filter_records,
    load_target_roles,
    title_matches,
)
from core.common.throttle import Throttle


class TestTargetRoles(unittest.TestCase):
    def test_selected_roles_match(self):
        for title in (
            "AI Engineer",
            "Senior Applied AI Engineer",
            "Generative AI Engineer",
            "LLM Engineer",
            "Agentic AI Engineer",
            "AI Software Engineer",
            "Machine Learning Engineer",
            "Prompt Engineer",
            "AI Full Stack Developer",
            "Staff AI Specialist, Payments",
        ):
            self.assertTrue(title_matches(title), title)

    def test_unchecked_roles_excluded_without_ai_signal(self):
        for title in ("Python Developer", "Full Stack Developer", "Software Engineer"):
            self.assertFalse(title_matches(title), title)

    def test_short_tokens_need_word_boundaries(self):
        # "email" contains 'ai' and "html" contains 'ml' — neither is an AI role.
        self.assertFalse(title_matches("Email Marketing Manager"))
        self.assertFalse(title_matches("Senior HTML Developer"))

    def test_config_override(self):
        roles = load_target_roles({"target_roles": ["Data Scientist"]})
        self.assertEqual(roles, ["Data Scientist"])
        self.assertEqual(load_target_roles({}), DEFAULT_TARGET_ROLES)

    def test_filter_records_keeps_shape(self):
        rows = [
            {"title": "AI Engineer", "url": "u1"},
            {"title": "Python Developer", "url": "u2"},
            {"title": "Senior ML Engineer", "url": "u3"},
        ]
        kept = filter_records(rows)
        self.assertEqual([r["url"] for r in kept], ["u1", "u3"])


class TestPauseSentinel(unittest.TestCase):
    def test_pause_blocks_until_removed(self):
        with tempfile.TemporaryDirectory() as td:
            pause = Path(td) / "PAUSE"
            pause.write_text("paused")
            th = Throttle(min_delay_sec=0.0, csv_path=str(Path(td) / "none.csv"),
                          stop_file=str(Path(td) / "STOP"), pause_file=str(pause))

            def release():
                time.sleep(0.15)
                pause.unlink()

            import threading
            threading.Thread(target=release, daemon=True).start()
            t0 = time.time()
            th.wait_if_paused(poll_sec=0.05)
            self.assertGreaterEqual(time.time() - t0, 0.1)
            self.assertFalse(pause.exists())

    def test_stop_breaks_pause_wait(self):
        with tempfile.TemporaryDirectory() as td:
            pause = Path(td) / "PAUSE"
            stop = Path(td) / "STOP"
            pause.write_text("p")
            stop.write_text("s")
            th = Throttle(min_delay_sec=0.0, csv_path=str(Path(td) / "none.csv"),
                          stop_file=str(stop), pause_file=str(pause))
            started = time.time()
            th.wait_if_paused(poll_sec=0.05, max_wait_sec=1.0)
            self.assertLess(time.time() - started, 0.6)


if __name__ == "__main__":
    unittest.main()
