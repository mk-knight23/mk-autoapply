import unittest
from unittest.mock import MagicMock, patch

from core.platforms.ats import human_resume as resume


class ResumeGuardTests(unittest.TestCase):
    def test_final_guard(self):
        for missing in (True, False):
            with self.subTest(missing=missing):
                button = MagicMock()
                with (
                    patch.object(resume, "_family_config", return_value=(None, (), None, "test")),
                    patch.object(resume, "_already_confirmed", return_value=False),
                    patch.object(resume, "inspect_current_form", return_value={"empty_required": "", "submit_available": True}),
                    patch.object(resume, "dismiss_cookie_banner"),
                    patch.object(resume, "find_visible_submit_button", return_value=None if missing else button),
                    patch.object(resume, "capture_submission_baseline", return_value=MagicMock(baseline_available=True)),
                    patch("core.common.pause.is_paused", return_value=True),
                ):
                    result = resume.resume_submission(MagicMock(), family="test", send=True)
                self.assertEqual(result["reason"], "no_submit_button" if missing else "paused")
                button.click.assert_not_called()
