import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from core.candidates import CandidateRegistry, run_scheduler_tick
from core.candidates.context import CandidateContext


class DispatchHoldTests(unittest.TestCase):
    def test_hold_after_eligibility_blocks_dispatch(self):
        for scope in ("global", "candidate"):
            with self.subTest(scope=scope), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                registry = CandidateRegistry(data_dir=root / "data", repo_root=root)
                cid = "MK-0001"
                registry.create_candidate(candidate_id=cid, full_name="Synthetic", is_owner=True,
                                          email="fixture@example.com", live_apply_allowed=True)
                registry.upsert_schedule(cid, enabled=True, mode="live", timezone_name="UTC")
                ctx = registry.get_context(cid)

                def late_hold(*args, **kwargs):
                    (root / "STOP" if scope == "global" else ctx.stop_file).touch()
                    return True, "ok"

                executor = Mock(return_value=0)
                with patch.object(CandidateContext, "can_submit", side_effect=late_hold):
                    results = run_scheduler_tick(
                        registry, executor=executor, now_utc=datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
                    )
                executor.assert_not_called()
                self.assertEqual(results[0]["reason"], "stop_file_active")
