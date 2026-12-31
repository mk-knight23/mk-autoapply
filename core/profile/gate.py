"""Profile-first gate: verify (and optionally populate) a platform profile before applying.

``ensure_platform_profile`` is the single entry point used by
``scripts/ops/profile_setup.py`` and by ``scripts/run.py`` before any platform
application run: a platform is only allowed to apply after its profile has been
verified complete (or populated in the same call with ``send=True``).
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from core.profile import adapters as adapters_mod
from core.profile.base import ProfileStatus
from core.profile.payload import build_payload, fingerprint as payload_fingerprint

STATUS_PATH = "logs/profile_status.json"
_LOCK = threading.Lock()


def _read_status(path: Path | str = STATUS_PATH) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def record_status(status: ProfileStatus, path: Path | str = STATUS_PATH) -> None:
    """Persist one platform's profile status (process- and thread-safe read-modify-write)."""
    import os
    from core.common.filelock import locked_path

    p = Path(path)
    with _LOCK, locked_path(p):
        data = _read_status(p)
        data[status.platform] = status.to_dict()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(p)


def last_status(platform: str, path: Path | str = STATUS_PATH) -> dict[str, Any] | None:
    return _read_status(path).get((platform or "").strip().lower())


def resolve_adapter(platform: str, adapters: dict[str, Any] | None = None) -> Any:
    """Resolve a platform name to its profile adapter (aliases + not-applicable aware)."""
    platform = (platform or "").strip().lower()
    if platform in adapters_mod.NOT_APPLICABLE:
        return None
    if adapters is not None:
        key = adapters_mod.ALIASES.get(platform, platform)
        return adapters.get(key) or adapters.get(platform)
    return adapters_mod.get_adapter(platform)


def ensure_platform_profile(
    platform: str,
    profile: dict[str, Any] | None = None,
    answers: dict[str, str] | None = None,
    profile_dir: str = "./user_data",
    send: bool = False,
    allow_populate: bool = True,
    adapters: dict[str, Any] | None = None,
    context_factory: Any = None,
    status_path: str = STATUS_PATH,
    port: int | None = None,
) -> ProfileStatus:
    """Verify a platform profile; populate missing facts when allowed; record the outcome.

    Returns a ProfileStatus. ``status.ready()`` is True only for ``ready`` (or
    ``not_applicable`` for platforms with no profile concept).
    """
    platform = (platform or "").strip().lower()
    adapter = resolve_adapter(platform, adapters=adapters)
    if adapter is None:
        return ProfileStatus(platform, "not_applicable", notes=["no platform profile concept"])

    payload = build_payload(profile or {}, answers or {})
    fp = payload_fingerprint(payload)
    prev = _read_status(status_path).get(platform) or {}
    facts_changed = bool(prev.get("fingerprint")) and prev.get("fingerprint") != fp
    ctx_factory = context_factory
    if ctx_factory is None:
        from core.common.browser import get_context

        ctx_factory = get_context

    ctx_kwargs: dict[str, Any] = {
        "profile_dir": profile_dir,
        "headless": False,
        "keep_open": True,
        "new_tab": True,
    }
    if port is not None:
        ctx_kwargs["port"] = int(port)

    try:
        with ctx_factory(**ctx_kwargs) as (_ctx, page):
            st = adapter.verify(page, payload)
            needs_populate = st.status == "incomplete" or (st.status == "ready" and facts_changed)
            if needs_populate and allow_populate:
                if st.status == "ready" and facts_changed and not send:
                    # New facts exist (profile.json/answers.json changed) but this is a dry run.
                    st.notes.append("profile facts changed since last sync — run with --send to push the upgrade")
                else:
                    prior_status = st.status
                    pop = adapter.populate(page, payload, answers=answers or {}, send=send)
                    if pop.filled and not pop.saved:
                        if prior_status == "ready":
                            # Upgrade filled in the form but could not be saved: the previously
                            # verified profile is still intact, so keep "ready" with a note.
                            pop.status = "ready"
                            pop.notes.append("upgrade filled but not saved (no Save button found); prior verified profile still in place")
                        else:
                            pop.status = "incomplete"
                            pop.notes.append("dry-run: fields filled in the form but not saved (use --send / --profile-send)")
                    elif pop.status == "ready" and pop.saved:
                        # Re-verify what was actually persisted.
                        try:
                            st2 = adapter.verify(page, payload)
                            pop.missing = list(st2.missing)
                            pop.status = st2.status
                            pop.notes.extend(st2.notes)
                        except Exception:
                            pass
                    st = pop
            elif st.status == "incomplete" and not allow_populate:
                st.notes.append("populate disabled (verify-only)")
    except Exception as exc:  # never crash a run because of the profile gate
        st = ProfileStatus(platform, "error", notes=[f"profile check failed: {str(exc)[:160]}"])
        needs_populate = False
    if st.status in ("ready", "not_applicable") and (not facts_changed or st.saved or (send and not needs_populate)):
        st.fingerprint = fp
    else:
        st.fingerprint = str(prev.get("fingerprint") or "")
    record_status(st, path=status_path)
    return st


def ensure_platforms_for_run(
    platforms: list[str],
    profile: dict[str, Any] | None = None,
    answers: dict[str, str] | None = None,
    **kwargs: Any,
) -> dict[str, ProfileStatus]:
    """Run the gate for each platform in a run; returns platform -> ProfileStatus."""
    out: dict[str, ProfileStatus] = {}
    for p in platforms:
        out[p] = ensure_platform_profile(p, profile=profile, answers=answers, **kwargs)
    return out
