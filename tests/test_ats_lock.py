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


class TestPerCandidateLockPath(unittest.TestCase):
    def test_lock_path_is_scoped_per_candidate(self) -> None:
        self.assertEqual(mk_run._ats_lock_path("ats", "MK-0002"), ".ats_run_MK-0002_ats.lock")
        self.assertNotEqual(
            mk_run._ats_lock_path("ats", "MK-0002"),
            mk_run._ats_lock_path("ats", "MK-0003"),
        )

    def test_lock_path_falls_back_to_family_and_default(self) -> None:
        self.assertEqual(mk_run._ats_lock_path("ats", None), ".ats_run_ats.lock")
        self.assertEqual(mk_run._ats_lock_path(None, None), ".ats_run.lock")
        self.assertEqual(mk_run._ats_lock_path(None, "mk-0002"), ".ats_run_MK-0002.lock")


if __name__ == "__main__":
    unittest.main()
