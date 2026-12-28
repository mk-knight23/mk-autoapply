"""Tests for the bounded browser slot pool, resource modes and pressure hysteresis."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from core.orchestration import browser_pool as bp


def _snapshot(state: str, *, at: float | None = None, swap_mb: float = 0.0) -> bp.PressureSnapshot:
    return bp.PressureSnapshot(state=state, host_state="green", available_memory_pct=50.0, available_memory_mb=8000.0,
                               total_memory_mb=16384.0, load_per_core=0.5, swap_used_mb=swap_mb,
                               at=at if at is not None else time.time())


class ModeConfigTests(unittest.TestCase):
    def test_default_mode_is_balanced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(bp.load_mode(tmp), "balanced")

    def test_set_and_load_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bp.set_mode(tmp, "economy")
            self.assertEqual(bp.load_mode(tmp), "economy")
            bp.set_mode(tmp, "maximum")
            self.assertEqual(bp.load_mode(tmp), "maximum")
            with self.assertRaises(ValueError):
                bp.set_mode(tmp, "turbo")

    def test_slot_caps_by_mode_and_pressure(self) -> None:
        self.assertEqual(bp.slot_cap_for("economy", "NORMAL"), 1)
        self.assertEqual(bp.slot_cap_for("balanced", "NORMAL"), 2)
        self.assertEqual(bp.slot_cap_for("balanced", "ELEVATED"), 1)
        self.assertEqual(bp.slot_cap_for("balanced", "HIGH"), 0)
        self.assertEqual(bp.slot_cap_for("balanced", "CRITICAL"), 0)
        self.assertEqual(bp.slot_cap_for("economy", "CRITICAL"), 0)

    def test_maximum_mode_respects_measured_capacity(self) -> None:
        small = mock.Mock(total_memory_mb=4096.0)
        big = mock.Mock(total_memory_mb=16384.0)
        with mock.patch.object(bp.host_resources, "collect_snapshot", return_value=small):
            # 45% of 4 GB = 1.8 GB -> only 1 browser at 1.6 GB each
            self.assertEqual(bp.slot_cap_for("maximum", "NORMAL"), 1)
        with mock.patch.object(bp.host_resources, "collect_snapshot", return_value=big):
            self.assertEqual(bp.slot_cap_for("maximum", "NORMAL"), 4)
        self.assertEqual(bp.slot_cap_for("maximum", "ELEVATED"), 2)
        self.assertEqual(bp.slot_cap_for("maximum", "HIGH"), 1)


class PressureHysteresisTests(unittest.TestCase):
    def test_escalates_immediately_and_de_escalates_after_cooldown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = bp.PressureState(tmp, cooldown_sec=120.0)
            first = state.update(_snapshot("HIGH", at=1000.0))
            self.assertEqual(first["state"], "HIGH")
            # still inside the cooldown: stays HIGH although the raw reading is NORMAL
            still = state.update(_snapshot("NORMAL", at=1050.0))
            self.assertEqual(still["state"], "HIGH")
            self.assertEqual(still["raw_state"], "NORMAL")
            # after the cooldown window it de-escalates
            later = state.update(_snapshot("NORMAL", at=1200.0))
            self.assertEqual(later["state"], "NORMAL")
            # a new spike escalates immediately again
            spike = state.update(_snapshot("CRITICAL", at=1205.0))
            self.assertEqual(spike["state"], "CRITICAL")

    def test_no_flapping_between_adjacent_states(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = bp.PressureState(tmp, cooldown_sec=60.0)
            state.update(_snapshot("ELEVATED", at=100.0))
            for offset in (1, 5, 10, 20, 30):
                self.assertEqual(state.update(_snapshot("NORMAL", at=100.0 + offset))["state"], "ELEVATED")
            self.assertEqual(state.update(_snapshot("NORMAL", at=200.0))["state"], "NORMAL")


class SlotPoolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)

    def _pool(self, mode: str = "balanced", pressure: str = "NORMAL") -> bp.BrowserSlotPool:
        return bp.BrowserSlotPool(self.data, mode=mode, pressure_override=pressure, poll_sec=0.01)

    def test_balanced_allows_two_heavy_browsers_then_blocks(self) -> None:
        pool = self._pool()
        a = pool.try_acquire("MK-0002")
        b = pool.try_acquire("MK-0003")
        c = pool.try_acquire("MK-0004")
        self.assertIsNotNone(a)
        self.assertIsNotNone(b)
        self.assertIsNone(c)
        self.assertEqual(len(pool.active_leases()), 2)
        self.assertTrue(pool.release(b))
        d = pool.try_acquire("MK-0004")
        self.assertIsNotNone(d)
        pool.release(a)
        pool.release(d)

    def test_one_slot_per_candidate(self) -> None:
        pool = self._pool()
        a = pool.try_acquire("MK-0002")
        self.assertIsNotNone(a)
        self.assertIsNone(pool.try_acquire("MK-0002"))
        pool.release(a)

    def test_economy_mode_allows_one(self) -> None:
        pool = self._pool(mode="economy")
        self.assertEqual(pool.budget(), 1)
        a = pool.try_acquire("MK-0002")
        self.assertIsNotNone(a)
        self.assertIsNone(pool.try_acquire("MK-0003"))
        pool.release(a)

    def test_high_pressure_admits_nothing(self) -> None:
        pool = self._pool(pressure="HIGH")
        self.assertEqual(pool.budget(), 0)
        self.assertIsNone(pool.try_acquire("MK-0002"))
        pool_elevated = self._pool(pressure="ELEVATED")
        self.assertEqual(pool_elevated.budget(), 1)
        lease = pool_elevated.try_acquire("MK-0002")
        self.assertIsNotNone(lease)
        self.assertIsNone(pool_elevated.try_acquire("MK-0003"))
        pool_elevated.release(lease)

    def test_release_verifies_owner(self) -> None:
        pool = self._pool()
        lease = pool.try_acquire("MK-0002")
        self.assertFalse(pool.release(lease, candidate_id="MK-0003"))
        self.assertEqual(len(pool.active_leases()), 1)
        self.assertFalse(pool.release({**lease.to_dict(), "pid": os.getpid() + 1}))
        self.assertEqual(len(pool.active_leases()), 1)
        self.assertTrue(pool.release(lease))

    def test_stale_lease_with_dead_pid_is_reclaimed(self) -> None:
        pool = self._pool()
        slot = pool.slots_dir / "slot-1.lease"
        slot.parent.mkdir(parents=True, exist_ok=True)
        slot.write_text('{"candidate_id": "MK-0009", "pid": 999999, "purpose": "apply"}', encoding="utf-8")
        self.assertEqual(pool.active_leases(), [])
        lease = pool.try_acquire("MK-0002")
        self.assertIsNotNone(lease)
        pool.release(lease)

    def test_fair_order_prefers_least_recently_granted(self) -> None:
        pool = self._pool()
        grants = {"MK-0002": 300.0, "MK-0003": 100.0, "MK-0004": 200.0}
        (pool.slots_dir / "last_grant.json").write_text(
            __import__("json").dumps(grants), encoding="utf-8"
        )
        self.assertEqual(pool.fair_order(["MK-0002", "MK-0003", "MK-0004"]), ["MK-0003", "MK-0004", "MK-0002"])

    def test_slot_context_manager_releases(self) -> None:
        pool = self._pool()
        with pool.slot("MK-0002") as lease:
            self.assertIsNotNone(lease)
            self.assertEqual(len(pool.active_leases()), 1)
        self.assertEqual(pool.active_leases(), [])
        self.assertEqual([p.name for p in pool.slots_dir.glob("*.lease")], [])

    def test_status_reports_mode_pressure_and_leases(self) -> None:
        pool = self._pool()
        pool.pressure_override = None
        with mock.patch.object(bp, "sample_pressure", return_value=_snapshot("NORMAL")):
            pool.pressure.update(_snapshot("NORMAL"))
            status = pool.status()
            self.assertIn(status["mode"], bp.RESOURCE_MODES)
            self.assertEqual(status["slot_cap"], 2)
            self.assertEqual(status["active_slots"], 0)

    def test_slot_cap_never_exceeds_max_slots(self) -> None:
        pool = bp.BrowserSlotPool(self.data, mode="maximum", max_slots=2, pressure_override="NORMAL")
        with mock.patch.object(bp.host_resources, "collect_snapshot", return_value=mock.Mock(total_memory_mb=65536.0)):
            self.assertEqual(pool.budget(), 2)


if __name__ == "__main__":
    unittest.main()
