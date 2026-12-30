"""Regression tests ensuring read-only doctor and logger imports never create cwd/logs/."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.common.logger import get_logger
from core.diagnostics.doctor import check_resource_governor


class ReadOnlyDoctorAndLazyLoggerTests(unittest.TestCase):
    def test_lazy_logger_does_not_create_dir_until_emit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp) / "logs"
            logger_name = f"test_lazy_{os.getpid()}_{id(self)}"
            with mock.patch.dict(os.environ, {"MK_LOG_DIR": str(log_dir)}, clear=False):
                logger = get_logger(logger_name)
                try:
                    self.assertFalse(log_dir.exists())
                finally:
                    for h in list(logger.handlers):
                        h.close()
                        logger.removeHandler(h)

    def test_check_resource_governor_does_not_write_cwd_logs(self) -> None:
        orig_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                env = {k: v for k, v in os.environ.items() if k not in ("MK_LOG_DIR", "MK_TAB_STATE_ROOT")}
                with mock.patch.dict(os.environ, env, clear=True):
                    res = check_resource_governor()
                    self.assertIn(res.status, ("ok", "warn"))
                    self.assertEqual(list(Path(tmp).iterdir()), [])
            finally:
                os.chdir(orig_cwd)


if __name__ == "__main__":
    unittest.main()
