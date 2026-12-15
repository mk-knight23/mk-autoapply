"""ATS run lock: a killed owner must not block the next run for three hours."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("mk_run", ROOT / "scripts" / "run.py")
mk_run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mk_run)


def _dead_pid() -> int:
    proc = subprocess.Popen(["/usr/bin/true"])
    proc.wait()
    return proc.pid


class TestAtsLock(unittest.TestCase):
    def setUp(self) -> None:
        self._cwd = os.getcwd()
        self._tmp = tempfile.TemporaryDirectory()
        os.chdir(self._tmp.name)

    def tearDown(self) -> None:
        try:
            Path(".ats_run.lock").unlink()
        except OSError:
            pass
        os.chdir(self._cwd)
        self._tmp.cleanup()

    def test_pid_alive_false_for_dead_pid(self) -> None:
        self.assertFalse(mk_run._pid_alive(str(_dead_pid())))
        self.assertFalse(mk_run._pid_alive(""))
        self.assertFalse(mk_run._pid_alive("not-a-pid"))
        self.assertTrue(mk_run._pid_alive(str(os.getpid())))

    def test_stale_lock_with_dead_pid_is_reclaimed(self) -> None:
        Path(".ats_run.lock").write_text(str(_dead_pid()), encoding="utf-8")
        self.assertTrue(mk_run._acquire_ats_lock())
        self.assertEqual(Path(".ats_run.lock").read_text(encoding="utf-8").strip(), str(os.getpid()))

    def test_live_lock_is_respected(self) -> None:
        Path(".ats_run.lock").write_text(str(os.getppid()), encoding="utf-8")
        self.assertFalse(mk_run._acquire_ats_lock())
        self.assertEqual(Path(".ats_run.lock").read_text(encoding="utf-8").strip(), str(os.getppid()))


if __name__ == "__main__":
    unittest.main()
