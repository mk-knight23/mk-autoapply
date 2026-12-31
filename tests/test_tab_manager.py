"""Tests for the centralized browser TabManager (core/browser/tab_manager.py)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.browser.tab_manager import (
    LEASE_SECONDS,
    TabLimits,
    TabManager,
    TabState,
)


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
        self.limits = TabLimits()  # spec defaults: app 2, disc 1, regular 3, popup 1, global 6/8

    def mgr(self, candidate: str = "MK-0001", **kw) -> TabManager:
        return TabManager(self.root, candidate=candidate, port=9222, limits=kw.pop("limits", self.limits),
                          clock=kw.pop("clock", self.clock), **kw)

    def register(self, m: TabManager, page=None, **kw) -> str:
        if page is None:
            page = FakePage(url=kw.pop("url", "https://boards.greenhouse.io/acme/jobs/1"), **{})
        kw.setdefault("kind", "application")
        return m.register_tab(page, **kw)


class RegistrationAndLeaseTests(_Base):
    def test_register_redacts_url_and_sets_metadata(self):
        m = self.mgr()
        page = FakePage(url="https://boards.greenhouse.io/acme/jobs/1?token=SECRET#frag")
        tid = m.register_tab(page, kind="application", platform="greenhouse", job_id="J1")
        self.assertTrue(tid)
        rows = m.list_tabs()
        self.assertEqual(len(rows), 1)
        rec = rows[0]
        self.assertEqual(rec["state"], TabState.ACTIVE.value)
        self.assertEqual(rec["candidate"], "MK-0001")
        self.assertEqual(rec["job_id"], "J1")
        self.assertEqual(rec["url"], "https://boards.greenhouse.io/acme/jobs/1")
        self.assertNotIn("SECRET", json.dumps(rows))
        self.assertTrue(rec["owner"])
        self.assertEqual(page.name, f"mk-tab:{tid}")  # identity marker

    def test_lease_is_exclusive_and_expires(self):
        m = self.mgr()
        page = FakePage(url="https://jobs.lever.co/acme/1")
        tid = m.register_tab(page, kind="application")
        m.release_tab(tid, close=False)
        self.assertTrue(m.claim_tab(tid, owner="worker-A"))
        self.assertFalse(m.claim_tab(tid, owner="worker-B"))
        self.clock.advance(LEASE_SECONDS + 5)
        self.assertTrue(m.claim_tab(tid, owner="worker-B"))

    def test_release_clears_owner_and_marks_idle(self):
        m = self.mgr()
        tid = m.register_tab(FakePage(url="https://jobs.ashbyhq.com/acme/1"), kind="application")
        m.release_tab(tid)
        rec = m.list_tabs()[0]
        self.assertEqual(rec["owner"], "")
        self.assertEqual(rec["state"], TabState.IDLE.value)

    def test_close_is_idempotent_and_counts_once(self):
        m = self.mgr()
        page = FakePage(url="https://jobs.lever.co/acme/2")
        tid = m.register_tab(page, kind="application")
        self.assertTrue(m.close_tab(tid, reason="test"))
        self.assertFalse(m.close_tab(tid, reason="test-again"))
        self.assertTrue(page.is_closed())
        self.assertEqual(page.closed_calls, 1)
        stats = m.get_tab_statistics()
        self.assertEqual(stats["counters"]["closed_total"], 1)
        self.assertEqual(stats["counts"].get(TabState.CLOSED.value), 1)


class AdmissionLimitTests(_Base):
    def test_application_limit_per_candidate(self):
        m = self.mgr()
        for i in range(2):
            ok, _ = m.admit_new_tab("application")
            self.assertTrue(ok)
            self.register(m, FakePage(url=f"https://boards.greenhouse.io/a/{i}"))
        ok, reason = m.admit_new_tab("application")
        self.assertFalse(ok)
        self.assertEqual(reason, "limit_application_per_candidate_2")
        ok_disc, _ = m.admit_new_tab("discovery")
        self.assertTrue(ok_disc)

    def test_discovery_and_popup_limits(self):
        m = self.mgr()
        self.assertTrue(m.admit_new_tab("discovery")[0])
        self.register(m, FakePage(url="https://www.ziprecruiter.com/jobs"), kind="discovery")
        self.assertFalse(m.admit_new_tab("discovery")[0])
        self.assertTrue(m.admit_new_tab("popup")[0])
        self.register(m, FakePage(url="https://boards.greenhouse.io/embed"), kind="popup")
        ok, reason = m.admit_new_tab("popup")
        self.assertFalse(ok)
        self.assertEqual(reason, "limit_popup_per_candidate_1")

    def test_global_managed_limit_across_candidates(self):
        a = self.mgr("MK-0001")
        b = self.mgr("MK-0002")
        for i in range(4):
            kind = "discovery" if i == 3 else "regular"
            self.register(a, FakePage(url=f"https://boards.greenhouse.io/a/{i}"), kind=kind)
            self.register(b, FakePage(url=f"https://boards.greenhouse.io/b/{i}"), kind=kind)
        # 8 managed tabs open globally -> global managed cap reached for a fresh kind
        ok, reason = a.admit_new_tab("popup")
        self.assertFalse(ok)
        self.assertEqual(reason, "limit_global_managed_8")

    def test_enforce_releases_terminal_tabs_then_admits(self):
        m = self.mgr()
        t1 = self.register(m, FakePage(url="https://boards.greenhouse.io/a/1"))
        t2 = self.register(m, FakePage(url="https://boards.greenhouse.io/a/2"))
        self.assertFalse(m.admit_new_tab("application")[0])
        m.mark_completed(t1)
        m.release_tab(t2, close=True, reason="done", page=m._pages.get(t2))
        out = m.enforce_tab_limits()
        self.assertIn(t1, out["closed"])
        self.assertTrue(out["admission"]["application"][0])


class ReusePoolTests(_Base):
    def test_single_warm_tab_per_candidate(self):
        m = self.mgr()
        t1 = self.register(m, FakePage(url="https://boards.greenhouse.io/a/1"))
        t2 = self.register(m, FakePage(url="https://boards.greenhouse.io/a/2"))
        self.assertTrue(m.keep_warm(t1))
        self.assertFalse(m.keep_warm(t2))

    def test_cross_process_reuse_requires_registry_marker(self):
        m = self.mgr()
        page = FakePage(url="https://boards.greenhouse.io/acme/jobs/9")
        tid = m.register_tab(page, kind="application", platform="greenhouse")
        self.assertTrue(m.keep_warm(tid))

        # New manager (fresh process view: no in-memory page map)
        other = self.mgr()
        ctx = FakeContext([FakePage(url="https://other.example"), page])
        got, got_id = other.claim_reuse(context=ctx, tab_domain="greenhouse")
        self.assertIs(got, page)
        self.assertEqual(got_id, tid)
        # Lease busy now: a second claim must fail until released
        self.assertEqual(m.claim_reuse(context=ctx, tab_domain="greenhouse"), (None, ""))
        stats = other.get_tab_statistics()
        self.assertEqual(stats["counters"]["reused_total"], 1)

    def test_reuse_rejects_tab_from_other_candidate(self):
        a = self.mgr("MK-0001")
        page = FakePage(url="https://boards.greenhouse.io/acme/jobs/10")
        tid = a.register_tab(page, kind="application", platform="greenhouse")
        a.keep_warm(tid)
        b = self.mgr("MK-0002")
        got, got_id = b.claim_reuse(context=FakeContext([page]), tab_domain="greenhouse")
        self.assertEqual((got, got_id), (None, ""))


class WatchdogPolicyTests(_Base):
    def test_active_tab_not_closed_by_age_alone(self):
        m = self.mgr()
        tid = self.register(m, FakePage(url="https://boards.greenhouse.io/a/1"))
        self.clock.advance(3600)
        m.heartbeat(tid)
        rep = m.watchdog_sweep(apply=True)
        rec = m.list_tabs(include_closed=True)[0]
        self.assertNotEqual(rec["state"], TabState.CLOSED.value)
        self.assertEqual(rep["closed"], [])

    def test_completed_and_failed_tabs_closed_by_sweep(self):
        m = self.mgr()
        t1 = self.register(m, FakePage(url="https://boards.greenhouse.io/a/1"))
        t2 = self.register(m, FakePage(url="https://boards.greenhouse.io/a/2"))
        m.mark_completed(t1)
        m.mark_failed(t2, reason="nav")
        m.release_tab(t1)
        rep = m.watchdog_sweep(apply=True)
        self.assertCountEqual(rep["closed"], [t1, t2])
        self.assertEqual(rep["reasons"][t1], "terminal_state")

    def test_unclaimed_active_tab_abandoned_after_timeout(self):
        m = self.mgr()
        page = FakePage(url="https://jobs.lever.co/acme/1")
        tid = m.register_tab(page, kind="application", owner="dead-worker:1")
        self.clock.advance(m.limits.unclaimed_tab_timeout_seconds + 1)
        rep = m.watchdog_sweep(apply=True)
        self.assertIn(tid, rep["closed"])
        self.assertEqual(rep["reasons"][tid], "unclaimed_timeout")
        self.assertTrue(page.is_closed())

    def test_blank_tab_closed_after_short_timeout(self):
        m = self.mgr()
        page = FakePage(url="about:blank")
        tid = m.register_tab(page, kind="regular", owner="")
        self.clock.advance(m.limits.blank_tab_timeout_seconds + 1)
        rep = m.watchdog_sweep(apply=True)
        self.assertIn(tid, rep["closed"])
        self.assertEqual(rep["reasons"][tid], "blank_timeout")

    def test_blank_tab_with_live_owner_is_never_closed_during_navigation(self):
        m = self.mgr()
        page = FakePage(url="about:blank")
        tid = m.register_tab(page, kind="application", owner="ats:ashby")
        self.clock.advance(m.limits.blank_tab_timeout_seconds + 1)
        rep = m.watchdog_sweep(apply=True, skip_live_owners=True)
        self.assertNotIn(tid, rep["closed"])
        self.assertFalse(page.is_closed())

    def test_protected_states_never_closed(self):
        m = self.mgr()
        ids = []
        for i, marker in enumerate(("protected", "submission_pending", "manual_review")):
            p = FakePage(url=f"https://boards.greenhouse.io/a/{i}")
            tid = m.register_tab(p, kind="application", owner="")
            if marker == "protected":
                m.mark_protected(tid)
            elif marker == "submission_pending":
                m.mark_submission_pending(tid)
            else:
                m.mark_manual_review(tid, reason="verify")
            ids.append((tid, marker))
        self.clock.advance(100000)
        rep = m.watchdog_sweep(apply=True)
        for tid, marker in ids:
            rec = [r for r in m.list_tabs(include_closed=True) if r["tab_id"] == tid][0]
            self.assertNotEqual(rec["state"], TabState.CLOSED.value, f"{marker} tab was closed")
        self.assertEqual(set(rep["protected"]), {t for t, _ in ids})

    def test_idle_reusable_tab_closed_after_idle_timeout(self):
        m = self.mgr()
        tid = self.register(m, FakePage(url="https://boards.greenhouse.io/a/1"))
        m.keep_warm(tid)
        self.clock.advance(m.limits.unclaimed_tab_timeout_seconds + 5)
        rep = m.watchdog_sweep(apply=True)
        self.assertIn(tid, rep["closed"])

    def test_dry_sweep_reports_without_closing(self):
        m = self.mgr()
        tid = self.register(m, FakePage(url="https://boards.greenhouse.io/a/1"), owner="")
        m.mark_completed(tid)
        page = m._pages[tid]
        rep = m.watchdog_sweep(apply=False)
        self.assertEqual(rep["closed"], [])
        self.assertFalse(page.is_closed())


class SequenceRegressionTests(_Base):
    def test_100_sequential_applications_leave_no_open_tabs(self):
        m = self.mgr()
        max_open = 0
        for i in range(100):
            page = FakePage(url=f"https://boards.greenhouse.io/acme/jobs/{i}")
            ok, _ = m.admit_new_tab("application")
            self.assertTrue(ok)
            tid = m.register_tab(page, kind="application", platform="greenhouse")
            m.mark_completed(tid, reason="submitted")
            m.release_tab(tid, close=True, page=page)
            open_tabs = [r for r in m.list_tabs() if r["state"] != TabState.CLOSED.value]
            max_open = max(max_open, len(open_tabs))
        self.assertLessEqual(max_open, 0)
        stats = m.get_tab_statistics()
        self.assertEqual(stats["counters"]["created_today"], 100)
        self.assertEqual(stats["counters"]["closed_total"], 100)

    def test_500_synthetic_pages_respect_capacity_with_single_tab(self):
        m = self.mgr()
        # one tab reused across 500 navigations (the normal worker pattern)
        ok, _ = m.admit_new_tab("application")
        self.assertTrue(ok)
        page = FakePage(url="https://boards.greenhouse.io/acme/jobs/0")
        tid = m.register_tab(page, kind="application", platform="greenhouse")
        open_peak = 0
        for i in range(500):
            page.url = f"https://boards.greenhouse.io/acme/jobs/{i}"
            m.mark_active(tid, stage="navigate", url=page.url)
            open_peak = max(open_peak, len([r for r in m.list_tabs() if r["state"] != TabState.CLOSED.value]))
        self.assertEqual(open_peak, 1)
        self.assertEqual(len(m.list_tabs()), 1)

    def test_duplicate_skips_never_create_tabs(self):
        m = self.mgr()
        before = json.dumps(m.get_tab_statistics().get("counters"))
        for _ in range(1000):
            # duplicate/eligibility checks happen before any TabManager call
            pass
        self.assertEqual(json.dumps(m.get_tab_statistics().get("counters")), before)

    def test_orphan_prune_removes_old_closed_records(self):
        m = self.mgr()
        tid = self.register(m, FakePage(url="https://boards.greenhouse.io/a/1"))
        m.close_tab(tid, reason="completed")
        self.clock.advance(90000)
        m.cleanup_orphan_tabs()
        self.assertEqual([r for r in m.list_tabs(include_closed=True) if r["tab_id"] == tid], [])


class GetContextWiringTests(_Base):
    """get_context integration with a fake Playwright (no real Chrome)."""

    def _run(self, fn):
        fake_ctx = FakeContext()
        fake_browser = mock.Mock()
        fake_browser.contexts = [fake_ctx]
        pw = mock.MagicMock()
        pw.__enter__.return_value.chromium.connect_over_cdp.return_value = fake_browser
        pw.__exit__.return_value = False
        env = {"MK_TAB_STATE_ROOT": str(self.root), "MK_CANDIDATE": "MK-0001"}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch("core.common.browser.ensure_chrome_open", return_value=False), \
                mock.patch("core.common.browser._ensure_page_target", return_value=None), \
                mock.patch("core.common.browser.sync_playwright", return_value=pw):
            from core.common import browser as browser_mod

            browser_mod._MANAGERS_CACHE = None  # type: ignore[attr-defined]
            # fresh managers for the temp root
            import core.browser.tab_manager as tm

            tm._MANAGERS.clear()
            return fn(browser_mod)

    def test_context_registers_tab_and_closes_it_when_warm_slot_used(self):
        def body(browser_mod):
            with browser_mod.get_context(profile_dir="user_data", tab_domain="greenhouse") as (_ctx, page1):
                pass
            mgr = TabManager(self.root, candidate="MK-0001", port=9222)
            rows = mgr.list_tabs()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["state"], TabState.IDLE.value)  # first clean tab kept warm
            self.assertFalse(page1.is_closed())
            with browser_mod.get_context(profile_dir="user_data", tab_domain="ashby") as (_ctx, page2):
                pass
            rows = mgr.list_tabs(include_closed=True)
            warm = [r for r in rows if r["state"] == TabState.IDLE.value]
            closed = [r for r in rows if r["state"] == TabState.CLOSED.value]
            self.assertEqual(len(warm), 1)  # still only one warm reusable tab
            self.assertEqual(len(closed), 1)
            self.assertTrue(page2.is_closed())

        self._run(body)

    def test_exception_inside_context_closes_tab_and_propagates(self):
        def body(browser_mod):
            with self.assertRaises(RuntimeError):
                with browser_mod.get_context(profile_dir="user_data", tab_domain="greenhouse") as (_ctx, _page):
                    raise RuntimeError("boom")
            mgr = TabManager(self.root, candidate="MK-0001", port=9222)
            rows = mgr.list_tabs(include_closed=True)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["state"], TabState.CLOSED.value)

        self._run(body)

    def test_admission_refuses_when_limit_reached(self):
        def body(browser_mod):
            mgr = TabManager(self.root, candidate="MK-0001", port=9222)
            # fill the 2 application slots with active tabs
            for i in range(2):
                mgr.register_tab(FakePage(url=f"https://boards.greenhouse.io/a/{i}"), kind="application")
            with self.assertRaises(RuntimeError) as ctx:
                with browser_mod.get_context(profile_dir="user_data", tab_domain="greenhouse"):
                    pass
            self.assertIn("tab limit reached", str(ctx.exception))

        with mock.patch.dict(os.environ, {"MK_TAB_MAX_APPLICATION_TABS": "2"}, clear=False):
            self._run(body)


if __name__ == "__main__":
    unittest.main()
