"""Verify scripts/tools/portal_submit.py is cleanly retired and fails closed."""

from __future__ import annotations

import contextlib
import importlib
import io
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


class TestPortalSubmitRetired(unittest.TestCase):
    def setUp(self) -> None:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))

    def test_portal_submit_imports_without_smartapply_walk(self) -> None:
        """Module must remain importable even though smartapply_walk has been deleted."""
        with mock.patch.dict(sys.modules, {"smartapply_walk": None}):
            sys.modules.pop("scripts.tools.portal_submit", None)
            mod = importlib.import_module("scripts.tools.portal_submit")
        self.assertTrue(hasattr(mod, "main"))

    def test_portal_submit_main_refuses_execution(self) -> None:
        """main() must exit with code 2 and direct operators to scripts/run.py."""
        from scripts.tools import portal_submit

        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            code = portal_submit.main(["--source", "glassdoor", "--country", "GB", "--limit", "5"])

        combined = f"{out_buf.getvalue()}\n{err_buf.getvalue()}"
        self.assertEqual(code, 2)
        self.assertIn("scripts/run.py --candidate <ID>", combined)
        self.assertIn("RETIRED", combined)

    def test_portal_submit_cli_exits_2(self) -> None:
        """Invoking the script directly via CLI must refuse execution with exit code 2."""
        script = ROOT / "scripts" / "tools" / "portal_submit.py"
        proc = subprocess.run(
            [sys.executable, str(script), "--source", "glassdoor", "--country", "GB", "--limit", "5"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        combined = f"{proc.stdout}\n{proc.stderr}"
        self.assertEqual(proc.returncode, 2)
        self.assertIn("scripts/run.py --candidate <ID>", combined)

    def test_portal_submit_legacy_helpers_raise(self) -> None:
        """Direct programmatic calls to legacy submit helpers must also fail closed."""
        from scripts.tools import portal_submit

        with self.assertRaisesRegex(RuntimeError, r"scripts/run\.py --candidate <ID>"):
            portal_submit.press_apply(None, "glassdoor")

        with self.assertRaisesRegex(RuntimeError, r"scripts/run\.py --candidate <ID>"):
            portal_submit.walk_to_submit(None, {}, {})


if __name__ == "__main__":
    unittest.main()
