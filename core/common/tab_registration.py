"""Helpers that route driver-created pages/popups through the TabManager.

Drivers create extra pages directly (``page.context.new_page()`` for replacement tabs,
apply tabs, offsite tabs, pass tabs; ``ctx.pages[-1]`` for popup tabs). Those pages used to
bypass tab admission, limits and the watchdog. These helpers give every such call site one
line:

  * :func:`managed_new_page` — reserve capacity atomically, create the page, register it;
  * :func:`adopt_page` — register an already-created page (popups / JS windows / redirects);
  * :func:`adopt_new_pages` — adopt every page that appeared since a ``before`` snapshot;
  * :func:`tab_id_for_page` — resolve the registry tab id for a live page.

Registration is best-effort (returns "" on registry trouble) because a registry bug must
not break an application run; *admission* for new pages is fail-safe (raises
``RuntimeError`` when capacity cannot be confirmed).
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any, Iterable

from core.common.errors import record_suppressed


def _manager(port: int | None = None):
    try:
        from core.browser.tab_manager import get_tab_manager

        return get_tab_manager(os.environ.get("MK_TAB_STATE_ROOT") or os.getcwd(), port=port)
    except Exception:  # noqa: BLE001
        return None


def tab_id_for_page(page: Any) -> str:
    """Registry tab id for a live Playwright page ("" when unregistered)."""
    if page is None:
        return ""
    tid = str(getattr(page, "_mk_tab_id", "") or "")
    if tid:
        return tid
    mgr = _manager()
    if mgr is None:
        return ""
    try:
        return str(mgr._page_ids.get(id(page), "") or "")
    except Exception:
        return ""


def is_registered(page: Any) -> bool:
    tid = tab_id_for_page(page)
    if not tid:
        return False
    mgr = _manager()
    if mgr is None:
        return True
    try:
        return tid in ((mgr._load().get("tabs") or {}))
    except Exception:
        return False


def managed_new_page(
    context: Any,
    *,
    kind: str = "application",
    platform: str = "",
    job_id: str = "",
    parent_tab_id: str = "",
    origin: str = "driver",
    reusable: bool = False,
) -> Any:
    """Create a new tab through TabManager admission (reserve → create → register).

    Raises ``RuntimeError`` when capacity/ownership cannot be confirmed (fail-safe).
    When the TabManager is unavailable (import/registry error unrelated to capacity) the
    legacy ``context.new_page()`` path is used so the application keeps working.
    """
    mgr = _manager()
    if mgr is None:
        return context.new_page()
    ok, token, reason = mgr.reserve_tab(kind or "application", ttl=30.0)
    if not ok:
        raise RuntimeError(f"tab admission refused ({reason}); not opening a new page")
    page = None
    try:
        page = context.new_page()
        mgr.register_tab(
            page, kind=kind, purpose=kind, platform=platform, job_id=job_id,
            parent_tab_id=parent_tab_id, origin=origin, reusable=reusable, reservation=token,
        )
        return page
    except Exception:
        try:
            if page is not None:
                page.close()
        except Exception as _suppressed_exc:  # noqa: BLE001
            record_suppressed("core.common.tab_registration.managed_new_page", _suppressed_exc)
        mgr.release_reservation(token)
        raise


def adopt_page(
    page: Any,
    *,
    kind: str = "popup",
    platform: str = "",
    job_id: str = "",
    parent_tab_id: str = "",
    origin: str = "driver_popup",
) -> str:
    """Register an already-created page (popup, redirect tab, replacement tab). Idempotent."""
    if page is None:
        return ""
    existing = tab_id_for_page(page)
    mgr = _manager()
    if mgr is None:
        return existing
    try:
        if existing and existing in (mgr._load().get("tabs") or {}):
            return existing
    except Exception:
        pass
    try:
        return mgr.register_tab(
            page, kind=kind, purpose=kind, platform=platform, job_id=job_id,
            parent_tab_id=parent_tab_id, origin=origin, reusable=False,
            state="POPUP" if kind == "popup" else "ACTIVE",
        )
    except Exception:
        return ""


def adopt_new_pages(
    before: Iterable[Any],
    context: Any,
    *,
    kind: str = "popup",
    platform: str = "",
    job_id: str = "",
    parent_tab_id: str = "",
    origin: str = "driver_popup",
) -> list[str]:
    """Adopt every page that appeared in ``context.pages`` since the ``before`` snapshot."""
    seen = {id(p) for p in before or []}
    out: list[str] = []
    try:
        pages = list(getattr(context, "pages", []) or [])
    except Exception:
        return out
    for page in pages:
        if id(page) in seen:
            continue
        if is_registered(page):
            continue  # already tracked — adoption is idempotent
        tid = adopt_page(page, kind=kind, platform=platform, job_id=job_id,
                         parent_tab_id=parent_tab_id, origin=origin)
        if tid:
            out.append(tid)
    return out


def tab_is_protected(page: Any) -> bool:
    """True when the registry says this page must not be closed (submission pending/protected/review)."""
    tid = tab_id_for_page(page)
    if not tid:
        return False
    mgr = _manager()
    if mgr is None:
        return False
    try:
        from core.browser.tab_manager import UNCLOSABLE_STATES

        rec = (mgr._load().get("tabs") or {}).get(tid) or {}
        return bool(
            rec.get("state") in UNCLOSABLE_STATES
            or rec.get("protected") or rec.get("submission_pending") or rec.get("manual_review")
        )
    except Exception:
        return False


def new_driver_tab(
    context: Any,
    *,
    old_page: Any = None,
    kind: str = "application",
    platform: str = "",
    job_id: str = "",
    parent_tab_id: str = "",
    origin: str = "driver_replacement",
) -> Any:
    """Create a driver replacement tab through admission, releasing the dead tab first.

    Returns the new page, or ``None`` when admission is refused (caller must not silently
    create another tab). Never raises.
    """
    mgr = _manager()
    if mgr is not None and old_page is not None:
        tid = tab_id_for_page(old_page)
        if tid:
            try:
                mgr.release_tab(tid, state="IDLE", close=True, reason="replaced")
            except Exception:
                pass
    try:
        return managed_new_page(context, kind=kind, platform=platform, job_id=job_id,
                                parent_tab_id=parent_tab_id, origin=origin, reusable=False)
    except Exception as exc:  # noqa: BLE001 - refusal is reported by returning None
        record_suppressed("core.common.tab_registration.new_driver_tab", exc)
        return None


@contextmanager
def driver_tab(page: Any, *, kind: str = "application", platform: str = "", job_id: str = "",
               parent_tab_id: str = "", origin: str = "driver"):
    """Adopt a driver-created page for the duration of a ``with`` block, then release it.

    Closing is skipped for protected tabs (submission pending / review / ambiguous outcome).
    """
    adopt_page(page, kind=kind, platform=platform, job_id=job_id, parent_tab_id=parent_tab_id,
               origin=origin)
    try:
        yield page
    finally:
        try:
            _hi_prot = False
            try:
                from core.common import human_intervention as _hi

                _hi_prot = bool(_hi.page_is_protected(page))
            except Exception:
                _hi_prot = False
            if not tab_is_protected(page) and not _hi_prot:
                release_driver_page(page, reason=f"{origin}_done")
                try:
                    if not page.is_closed():
                        page.close()
                except Exception:
                    pass
        except Exception:
            pass


def reactivate_loop_tab(page: Any, *, owner: str = "ats", lease_seconds: float = 90.0) -> bool:
    """Reset a reusable worker loop tab back to ACTIVE after a completed/failed item."""
    tid = tab_id_for_page(page)
    mgr = _manager()
    if mgr is None or not tid:
        return False
    try:
        import os

        from core.browser.tab_manager import TabState

        now = mgr.clock()

        def _upd(data: dict[str, Any]) -> None:
            rec = (data.get("tabs") or {}).get(tid)
            if not rec or rec.get("protected") or rec.get("submission_pending") or rec.get("manual_review"):
                return
            if rec.get("state") == TabState.CLOSED.value:
                return
            rec["state"] = TabState.ACTIVE.value
            rec["stage"] = "loop_active"
            rec["reusable"] = True
            rec["owner"] = owner
            rec["owner_pid"] = os.getpid()
            rec["last_activity_at"] = now
            rec["heartbeat_at"] = now
            rec["lease_expires_at"] = now + max(15.0, float(lease_seconds))

        mgr._mutate(_upd)
        return True
    except Exception:
        return False


def release_driver_page(page: Any, *, reason: str = "driver_done") -> None:
    """Release/close a driver-created page through the manager (best-effort, never raises)."""
    tid = tab_id_for_page(page)
    mgr = _manager()
    if mgr is None or not tid:
        return
    try:
        mgr.release_tab(tid, state="IDLE", close=True, reason=reason, page=page)
    except Exception:
        pass
