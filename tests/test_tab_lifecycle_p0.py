"""P0 tests: tab registration of driver pages, submission protection, fail-safe admission."""

from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from core.browser.tab_manager import TabLimits, TabManager, TabState


class FakeClock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = float(t)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += float(seconds)


class FakePage:
    def __init__(self, url: str = "about:blank", *, closed: bool = False) -> None:
        self.url = url
        self._closed = closed
        self.name = ""
        self.context = None
        self.closed_calls = 0

    def is_closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        self.closed_calls += 1
        self._closed = True

    def evaluate(self, script, arg=None):
        if "window.name = v" in str(script):
            self.name = str(arg or "")
            return None
        if "return window.name" in str(script):
            return self.name
        return None

    def locator(self, *_a, **_kw):
        raise AttributeError("no locator on fake page")


class FakeContext:
    def __init__(self, pages=None) -> None:
        self.pages = list(pages or [])

    def new_page(self):
        p = FakePage()
        p.context = self
        self.pages.append(p)
        return p


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.clock = FakeClock()
        self.limits = TabLimits()

    def mgr(self, **kw) -> TabManager:
        return TabManager(self.root, candidate="MK-0001", port=9222,
                          limits=kw.pop("limits", self.limits), clock=kw.pop("clock", self.clock), **kw)


class RegistryCorruptionTests(_Base):
    def test_corrupt_registry_is_preserved_and_blocks_admission_until_repair(self):
        m = self.mgr()
        m.state_path.parent.mkdir(parents=True, exist_ok=True)
        m.state_path.write_text("{not valid json", encoding="utf-8")
        allowed, reason = m.admit_new_tab("application")
        self.assertFalse(allowed)
        self.assertEqual(reason, "registry_corrupted:run_browser_manager_repair")
        backups = list(m.state_path.parent.glob("tabs.json.corrupt-*"))
        self.assertEqual(len(backups), 1)
        self.assertIn("not valid json", backups[0].read_text(encoding="utf-8"))
        self.assertTrue(m.registry_recovery()["needs_repair"])

    def test_repair_reconstructs_only_verified_marked_pages(self):
        m = self.mgr()
        m.state_path.parent.mkdir(parents=True, exist_ok=True)
        m.state_path.write_text("corrupt", encoding="utf-8")
        self.assertFalse(m.admit_new_tab("application")[0])
        page = FakePage(url="https://boards.greenhouse.io/acme/jobs/1")
        page.name = "mk-tab:tab-verified-1"
        foreign = FakePage(url="https://mail.google.com/")
        foreign.name = "not-ours"
        dry = m.repair_registry(apply=False, pages=[page, foreign])
        self.assertEqual([t["tab_id"] for t in dry["verified_targets"]], ["tab-verified-1"])
        rep = m.repair_registry(apply=True, pages=[page, foreign])
        self.assertTrue(rep["applied"])
        self.assertEqual(rep["reconstructed"], 1)
        self.assertFalse(m.registry_recovery()["needs_repair"])
        rows = m.list_tabs()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["tab_id"], "tab-verified-1")
        self.assertFalse(rows[0]["reusable"])  # never reused without ownership
        self.assertEqual(rows[0]["origin"], "registry_repair")
        self.assertTrue(m.admit_new_tab("application")[0])

    def test_admission_fails_safe_when_registry_locked_or_broken(self):
        m = self.mgr()
        with mock.patch.object(TabManager, "_mutate", side_effect=TimeoutError("lock")):
            allowed, reason = m.admit_new_tab("application")
        self.assertFalse(allowed)
        self.assertEqual(reason, "admission_unavailable:TimeoutError")


class ReservationTests(_Base):
    def test_reserve_converts_to_registered_tab_and_counts_toward_limits(self):
        m = self.mgr(limits=TabLimits(max_application_tabs_per_candidate=1))
        ok, token, reason = m.reserve_tab("application")
        self.assertTrue(ok, reason)
        ok2, token2, reason2 = m.reserve_tab("application")
        self.assertFalse(ok2)
        self.assertIn("limit_application_per_candidate", reason2)
        self.assertEqual(token2, "")
        page = FakePage(url="https://jobs.lever.co/acme/1")
        tid = m.register_tab(page, kind="application", reservation=token)
        self.assertEqual(tid, token)  # reserved slot converted, not duplicated
        rows = m.list_tabs()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["state"], TabState.ACTIVE.value)
        self.assertEqual(rows[0]["purpose"], "application")
        self.assertEqual(page.name, f"mk-tab:{tid}")

    def test_release_reservation_frees_the_slot(self):
        m = self.mgr(limits=TabLimits(max_application_tabs_per_candidate=1))
        ok, token, _ = m.reserve_tab("application")
        self.assertTrue(ok)
        self.assertTrue(m.release_reservation(token))
        self.assertEqual(m.list_tabs(), [])  # released reservation leaves no record
        ok2, token2, _ = m.reserve_tab("application")
        self.assertTrue(ok2)
        self.assertEqual(len(m.list_tabs()), 1)
        self.assertNotEqual(token2, token)

    def test_expired_reservation_does_not_block_capacity(self):
        m = self.mgr(limits=TabLimits(max_application_tabs_per_candidate=1))
        ok, token, _ = m.reserve_tab("application", ttl=30)
        self.assertTrue(ok)
        self.clock.advance(60)
        ok2, _, reason = m.reserve_tab("application")
        self.assertTrue(ok2, reason)


class StaleLeaseFencingTests(_Base):
    def test_claim_succeeds_when_previous_owner_pid_is_dead(self):
        m = self.mgr()
        tid = m.register_tab(FakePage(url="https://jobs.lever.co/acme/1"), kind="application")
        rec = m.list_tabs()[0]
        # simulate a crashed worker: dead pid, lease still far in the future
        state = m._load()
        state["tabs"][tid]["owner_pid"] = 2_000_000_000
        state["tabs"][tid]["lease_expires_at"] = self.clock() + 10_000
        m._save(state)
        self.assertTrue(m.claim_tab(tid, owner="worker-B"))
        self.assertEqual(m.list_tabs()[0]["owner"], "worker-B")
        self.assertTrue(rec.get("owner"))

    def test_watchdog_treats_dead_owner_tab_as_unclaimed(self):
        m = self.mgr()
        tid = m.register_tab(FakePage(url="https://jobs.lever.co/acme/1"), kind="application")
        state = m._load()
        state["tabs"][tid]["owner_pid"] = 2_000_000_000
        state["tabs"][tid]["lease_expires_at"] = self.clock() + 10_000
        state["tabs"][tid]["last_activity_at"] = self.clock() - 500
        m._save(state)
        eff = m.classify(m.list_tabs()[0], now=self.clock())
        self.assertEqual(eff, TabState.ABANDONED.value)


class SubmissionProtectionTests(_Base):
    def test_submission_pending_tab_is_never_closed_by_watchdog_or_close_tab(self):
        m = self.mgr()
        page = FakePage(url="https://boards.greenhouse.io/acme/jobs/1")
        tid = m.register_tab(page, kind="application")
        m.release_tab(tid)
        m.mark_submission_pending(tid)
        self.assertEqual(m.list_tabs()[0]["state"], TabState.SUBMISSION_PENDING.value)
        # close attempt is refused, even with force=False through release
        self.assertFalse(m.close_tab(tid, reason="watchdog"))
        self.assertTrue(m.close_tab(tid, reason="operator", force=True))
        self.assertEqual(m.list_tabs(include_closed=True)[0]["state"], TabState.CLOSED.value)

    def test_watchdog_sweep_preserves_submission_pending_and_protected(self):
        m = self.mgr()
        tid = m.register_tab(FakePage(url="https://acme.test/apply"), kind="application")
        m.release_tab(tid)
        m.mark_submission_pending(tid)
        tid2 = m.register_tab(FakePage(url="https://acme.test/x"), kind="application")
        m.mark_protected(tid2)
        self.clock.advance(10_000)
        rep = m.watchdog_sweep(apply=True)
        self.assertIn(tid, rep["protected"])
        self.assertIn(tid2, rep["protected"])
        self.assertEqual(rep["closed"], [])

    def test_dependent_popup_pages_are_protected_with_parent(self):
        m = self.mgr()
        parent = m.register_tab(FakePage(url="https://indeed.com/viewjob?jk=1"), kind="application")
        child = m.register_tab(FakePage(url="https://smartapply.indeed.com/x"), kind="popup",
                               parent_tab_id=parent)
        self.assertEqual(m.children_of(parent), [child])
        m.mark_submission_pending(parent)
        rows = {r["tab_id"]: r for r in m.list_tabs()}
        self.assertTrue(rows[child]["protected"])
        self.assertEqual(rows[child]["state"], TabState.PROTECTED.value)
        self.assertEqual(rows[child]["stage"], "submission_dependency")
        self.assertFalse(m.close_tab(child, reason="watchdog"))

    def test_resolve_submission_outcomes(self):
        m = self.mgr()
        # submitted → COMPLETED, closable
        a = m.register_tab(FakePage(url="https://a.test/1"), kind="application")
        m.mark_submission_pending(a)
        m.resolve_submission(a, status="submitted", reason="ok_submitted")
        rec = {r["tab_id"]: r for r in m.list_tabs()}[a]
        self.assertEqual(rec["state"], TabState.COMPLETED.value)
        self.assertFalse(rec["submission_pending"])
        self.assertTrue(m.close_tab(a, reason="completed"))
        # ambiguous → stays protected, never closable
        b = m.register_tab(FakePage(url="https://b.test/1"), kind="application")
        m.mark_submission_pending(b)
        m.resolve_submission(b, status="submission_unknown", reason="no_confirmation")
        rec_b = {r["tab_id"]: r for r in m.list_tabs()}[b]
        self.assertTrue(rec_b["protected"])
        self.assertEqual(rec_b["stage"], "needs_reconciliation")
        self.assertFalse(m.close_tab(b, reason="cleanup"))
        # failed validation → released and terminal
        c = m.register_tab(FakePage(url="https://c.test/1"), kind="application")
        m.mark_submission_pending(c)
        m.resolve_submission(c, status="failed", reason="validation: missing phone")
        rec_c = {r["tab_id"]: r for r in m.list_tabs()}[c]
        self.assertEqual(rec_c["state"], TabState.FAILED.value)
        self.assertTrue(m.close_tab(c, reason="failed"))


class DriverTabRegistrationTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        from core.browser import tab_manager as tm

        self._env = mock.patch.dict(os.environ, {"MK_TAB_STATE_ROOT": str(self.root)})
        self._env.start()
        self.addCleanup(self._env.stop)
        tm._MANAGERS.clear()
        self.addCleanup(tm._MANAGERS.clear)

    def _manager(self) -> TabManager:
        from core.browser.tab_manager import get_tab_manager

        return get_tab_manager(str(self.root))

    def test_managed_new_page_registers_and_marks(self):
        from core.common.tab_registration import managed_new_page, tab_id_for_page

        m = self._manager()
        ctx = FakeContext()
        before = m._load().get("tabs") or {}
        page = managed_new_page(ctx, kind="application", platform="indeed", origin="test")
        tid = tab_id_for_page(page)
        self.assertTrue(tid)
        self.assertEqual(getattr(page, "_mk_tab_id"), tid)
        rows = m.list_tabs()
        self.assertEqual(len(rows) - len(before), 1)
        self.assertEqual(rows[-1]["origin"], "test")
        self.assertEqual(rows[-1]["platform"], "indeed")
        self.assertEqual(page.name, f"mk-tab:{tid}")

    def test_managed_new_page_refuses_when_limits_exhausted(self):
        from core.common.tab_registration import managed_new_page

        m = self._manager()
        m.limits = TabLimits(max_application_tabs_per_candidate=1)
        ctx = FakeContext()
        p1 = managed_new_page(ctx, kind="application", platform="indeed")
        self.assertTrue(p1)
        with self.assertRaises(RuntimeError) as cm:
            managed_new_page(ctx, kind="application", platform="indeed")
        self.assertIn("tab admission refused", str(cm.exception))
        # no page was created and the reservation was released
        self.assertEqual(len(ctx.pages), 1)
        self.assertEqual(len(m.list_tabs()), 1)

    def test_adopt_page_registers_popups_once(self):
        from core.common.tab_registration import adopt_new_pages, tab_id_for_page

        m = self._manager()
        parent_page = FakeContext()
        parent = m.register_tab(FakePage(url="https://indeed.com/viewjob?jk=1"), kind="application")
        before = list(parent_page.pages)
        popup = parent_page.new_page()
        popup.name = ""
        popup.url = "https://smartapply.indeed.com/apply"
        ids = adopt_new_pages(before, parent_page, kind="popup", platform="indeed", parent_tab_id=parent)
        self.assertEqual(len(ids), 1)
        self.assertEqual(tab_id_for_page(popup), ids[0])
        # second adoption is idempotent
        self.assertEqual(adopt_new_pages(before, parent_page, kind="popup", parent_tab_id=parent), [])
        rows = {r["tab_id"]: r for r in m.list_tabs()}
        self.assertEqual(rows[ids[0]]["parent_tab_id"], parent)
        self.assertEqual(rows[ids[0]]["state"], TabState.POPUP.value)
        self.assertTrue(rows[ids[0]]["owner"])

    def test_new_driver_tab_releases_dead_tab_and_returns_none_when_refused(self):
        from core.common.tab_registration import new_driver_tab

        m = self._manager()
        ctx = FakeContext()
        first = m.register_tab(FakePage(url="https://ziprecruiter.com/jobs"), kind="application",
                               platform="ziprecruiter", origin="initial")
        old_page = FakePage(url="https://ziprecruiter.com/jobs")
        old_page._mk_tab_id = first
        newp = new_driver_tab(ctx, old_page=old_page, platform="ziprecruiter", origin="replacement")
        self.assertIsNotNone(newp)
        rows = {r["tab_id"]: r for r in m.list_tabs(include_closed=True)}
        self.assertEqual(rows[first]["state"], TabState.CLOSED.value)
        # exhaust the limit → refusal returns None instead of silently opening a tab
        from core.common.tab_registration import release_driver_page

        release_driver_page(newp, reason="test_done")
        m.limits = TabLimits(max_application_tabs_per_candidate=1)
        ok, keep, _ = m.reserve_tab("application")
        self.assertTrue(ok, "reservation should fit the freed slot")
        before_pages = len(ctx.pages)
        self.assertIsNone(new_driver_tab(ctx, platform="ziprecruiter"))
        self.assertEqual(len(ctx.pages), before_pages)
        self.assertTrue(keep)


class LifecycleWiringTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        from core.browser import tab_manager as tm

        self._env = mock.patch.dict(os.environ, {"MK_TAB_STATE_ROOT": str(self.root)})
        self._env.start()
        self.addCleanup(self._env.stop)
        tm._MANAGERS.clear()
        self.addCleanup(tm._MANAGERS.clear)

    def _manager(self) -> TabManager:
        from core.browser.tab_manager import get_tab_manager

        return get_tab_manager(str(self.root))

    def test_capture_baseline_marks_pending_and_verify_resolves(self):
        from core.common import lifecycle

        m = self._manager()
        page = FakePage(url="https://boards.greenhouse.io/acme/jobs/1")
        tid = m.register_tab(page, kind="application")
        m.release_tab(tid)
        lifecycle.capture_submission_baseline(page, page)
        rec = {r["tab_id"]: r for r in m.list_tabs()}[tid]
        self.assertEqual(rec["state"], TabState.SUBMISSION_PENDING.value)
        lifecycle.resolve_submission_tab(page, status="submission_unknown", reason="no_confirmation")
        rec = {r["tab_id"]: r for r in m.list_tabs()}[tid]
        self.assertTrue(rec["protected"])
        lifecycle.resolve_submission_tab(page, status="submitted", reason="ok")
        rec = {r["tab_id"]: r for r in m.list_tabs()}[tid]
        self.assertEqual(rec["state"], TabState.COMPLETED.value)

    def test_unregistered_page_is_ignored_safely(self):
        from core.common import lifecycle

        page = FakePage(url="https://unknown.test/")
        baseline = lifecycle.capture_submission_baseline(page, page)
        self.assertTrue(baseline)
        lifecycle.resolve_submission_tab(page, status="failed", reason="x")


class RegistryGrowthTests(_Base):
    def test_closed_records_are_pruned_to_keep_registry_bounded(self):
        m = self.mgr()
        for i in range(230):
            tid = m.register_tab(FakePage(url=f"https://acme.test/jobs/{i}"), kind="application")
            m.close_tab(tid, reason="bulk")
        tabs = m._load().get("tabs") or {}
        closed = [r for r in tabs.values() if r.get("state") == TabState.CLOSED.value]
        self.assertLessEqual(len(closed), 200)
        self.assertGreaterEqual(len(closed), 190)


class LeaseHeartbeatTests(unittest.TestCase):
    def test_heartbeat_keeps_refreshing_and_stops(self):
        from core.common.browser import _start_lease_heartbeat

        class _Mgr:
            def __init__(self):
                self.calls = 0

            def heartbeat(self, tab_id):
                self.calls += 1

        mgr = _Mgr()
        stop = _start_lease_heartbeat(mgr, "tab-abcdef", interval=0.02)
        # Wait on observed heartbeat progress instead of sleeping a fixed span; a loaded
        # machine can delay the worker thread past any hard-coded sleep.
        deadline = time.monotonic() + 10.0
        while mgr.calls < 2 and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertGreaterEqual(mgr.calls, 2)
        stop.set()
        beat = next((t for t in threading.enumerate() if t.name == "mk-tab-hb-abcdef"), None)
        if beat is not None:
            beat.join(timeout=10.0)
            self.assertFalse(beat.is_alive(), "heartbeat thread ignored the stop event")
        calls_at_stop = mgr.calls
        time.sleep(0.08)
        self.assertEqual(mgr.calls, calls_at_stop)

    def test_heartbeat_keeps_tab_leased_past_initial_lease(self):
        # A leased tab is ACTIVE regardless of age; simulate heartbeat extending the lease.
        with tempfile.TemporaryDirectory() as tmp:
            clock = FakeClock()
            mgr = TabManager(tmp, candidate="MK-0001", port=9222, limits=TabLimits(), clock=clock)
            tid = mgr.register_tab(FakePage(url="https://acme.test/apply"), kind="application")
            rec = mgr._load()["tabs"][tid]
            clock.advance(200.0)  # past lease (90 s) and unclaimed timeout (120 s)
            self.assertEqual(mgr.classify(rec, now=clock()), TabState.ABANDONED.value)
            rec["lease_expires_at"] = clock() + 90.0
            rec["owner"] = "worker-1"
            self.assertEqual(mgr.classify(rec, now=clock()), TabState.ACTIVE.value)


if __name__ == "__main__":
    unittest.main()
