"""Direct Career Apply engine: resolve employer page, detect ATS, dispatch to a driver.

Public entry point used by portal drivers when they hit an offsite application link:

    result = apply_direct_job(page, job, answer_bank, profile, send=True)

The engine never bypasses CAPTCHAs/logins and never fabricates answers; it reuses the
existing ATS drivers (Greenhouse, Lever, Ashby, Workable) and the shared form-filler for
custom career forms. Unsupported ATS vendors return ``skipped`` with
``unsupported_ats_<name>`` so the caller can keep the legacy overflow behaviour.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from core.direct.ats import detect_ats, is_supported_ats
from core.direct.generic import apply_generic_form
from core.direct.matching import NOT_FOUND, should_proceed
from core.direct.resolver import CareerCache, resolve_career_target
from core.direct.statuses import to_vocab_status

DEFAULTS: dict[str, Any] = {
    "direct_career_apply": True,
    "prefer_direct_application": True,
    "allow_portal_fallback": True,
    "enable_career_discovery": True,
    "enable_ats_detection": True,
    "enable_cross_platform_dedup": True,
    "enable_career_cache": True,
    "career_search_timeout": 30,
    "max_career_search_retries": 2,
    "max_discovery_workers": 5,
    "max_application_workers": 2,
    "require_verified_job_match": True,
    "verify_submission": True,
    "allow_generic_form_handler": True,
}

_ENV_KEYS = {
    "DIRECT_CAREER_APPLY": "direct_career_apply",
    "PREFER_DIRECT_APPLICATION": "prefer_direct_application",
    "ALLOW_PORTAL_FALLBACK": "allow_portal_fallback",
    "ENABLE_CAREER_DISCOVERY": "enable_career_discovery",
    "ENABLE_ATS_DETECTION": "enable_ats_detection",
    "ENABLE_CROSS_PLATFORM_DEDUP": "enable_cross_platform_dedup",
    "ENABLE_CAREER_CACHE": "enable_career_cache",
    "CAREER_SEARCH_TIMEOUT": "career_search_timeout",
    "MAX_CAREER_SEARCH_RETRIES": "max_career_search_retries",
    "MAX_DISCOVERY_WORKERS": "max_discovery_workers",
    "MAX_APPLICATION_WORKERS": "max_application_workers",
    "REQUIRE_VERIFIED_JOB_MATCH": "require_verified_job_match",
    "VERIFY_SUBMISSION": "verify_submission",
}


def _coerce(value: Any, default: Any) -> Any:
    if isinstance(default, bool):
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    if isinstance(default, int):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default
    return value


def load_direct_config(config: dict[str, Any] | None = None, config_path: str = "config.yaml") -> dict[str, Any]:
    """Merge defaults <- config.yaml ``direct_career`` <- passed config dict <- env vars."""
    merged = dict(DEFAULTS)
    source: dict[str, Any] = {}
    if config is None:
        try:
            import yaml

            path = Path(config_path)
            if path.exists():
                loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                if isinstance(loaded, dict):
                    source = dict(loaded.get("direct_career") or {})
        except Exception:
            source = {}
    else:
        source = dict((config or {}).get("direct_career") or config or {})
    for key, value in source.items():
        if key in merged and value is not None:
            merged[key] = _coerce(value, merged[key])
    for env_key, cfg_key in _ENV_KEYS.items():
        raw = os.environ.get(env_key)
        if raw not in (None, ""):
            merged[cfg_key] = _coerce(raw, merged[cfg_key])
    return merged


def direct_enabled(config: dict[str, Any] | None = None) -> bool:
    cfg = config if config is not None else load_direct_config()
    return bool(cfg.get("direct_career_apply")) and bool(cfg.get("enable_career_discovery", True))


def _drivers(drivers: dict[str, Any] | None = None) -> dict[str, Any]:
    if drivers is not None:
        return drivers
    from core.platforms.ats import ashby, greenhouse, lever, smartrecruiters, teamtailor, workable

    return {
        "greenhouse": greenhouse,
        "lever": lever,
        "ashby": ashby,
        "workable": workable,
        "teamtailor": teamtailor,
        "smartrecruiters": smartrecruiters,
    }


# ATS vendors without a dedicated driver whose application forms are a single visible form
# the shared generic form handler can fill and submit (selected per-vendor after probing).
GENERIC_FALLBACK_ATS = ("bamboohr", "jazzhr", "personio", "recruitee", "breezy", "jobvite")


def apply_direct_job(
    page: Any,
    job: dict[str, Any],
    answer_bank: dict[str, str],
    profile: dict[str, Any],
    send: bool = False,
    answers_path: str = "logs/unknown_questions.json",
    config: dict[str, Any] | None = None,
    drivers: dict[str, Any] | None = None,
    cache_path: str = "logs/career_cache.json",
) -> dict[str, Any]:
    """Resolve the employer application target for ``job`` and apply through its ATS."""
    cfg = config if config is not None else load_direct_config()
    title = str(job.get("title") or "")
    company = str(job.get("company") or "")

    cache = CareerCache(cache_path) if cfg.get("enable_career_cache", True) else None
    target = resolve_career_target(
        job,
        cache=cache,
        allow_probe=bool(cfg.get("enable_career_discovery", True)) and str(job.get("company_domain") or "") != "",
        timeout=float(cfg.get("career_search_timeout", 30)),
        allow_portal_fallback=bool(cfg.get("allow_portal_fallback", True)),
    )
    if not target.get("url") or target.get("outcome") == "EXPIRED":
        return {
            "status": "skipped",
            "reason": "career_target_expired" if target.get("outcome") == "EXPIRED" else "career_target_not_found",
            "url": target.get("url") or "",
            "ats": target.get("ats") or "custom",
            "application_method": "direct",
            "match_status": target.get("outcome") or NOT_FOUND,
            "vocab_status": "EXPIRED" if target.get("outcome") == "EXPIRED" else "NOT_FOUND",
        }

    if cfg.get("require_verified_job_match", True) and not should_proceed(target.get("outcome", "VERIFIED_MATCH")):
        return {
            "status": "skipped",
            "reason": f"job_match_{str(target.get('outcome', '')).lower()}",
            "url": target["url"],
            "ats": target.get("ats") or "custom",
            "application_method": "direct",
            "match_status": target.get("outcome"),
        }

    url = str(target["url"])
    ats = detect_ats(url)
    method = "portal" if target.get("method") == "portal_fallback" else "direct"
    job_profile = dict(profile or {})

    res: dict[str, Any]
    if cfg.get("enable_ats_detection", True):
        ats = str(target.get("ats") or ats)
    if ats == "mygreenhouse":
        ats = "greenhouse"
    driver = _drivers(drivers).get(ats) if is_supported_ats(ats) else None
    if driver is not None:
        try:
            res = driver.apply_to_job(
                page=page,
                job_url=url,
                answer_bank=answer_bank,
                profile=job_profile,
                send=send,
                answers_path=answers_path,
                job_title=title,
                company=company,
            )
        except Exception as exc:
            res = {"status": "failed", "reason": f"direct_driver_error: {str(exc).splitlines()[0][:140]}", "url": url}
    elif cfg.get("allow_generic_form_handler", True) and (
        ats == "custom" or ats in GENERIC_FALLBACK_ATS
    ):
        res = apply_generic_form(
            page=page,
            job_url=url,
            answer_bank=answer_bank,
            profile=job_profile,
            send=send,
            answers_path=answers_path,
            company=company,
            title=title,
        )
    else:
        res = {"status": "skipped", "reason": f"unsupported_ats_{ats}", "url": url}

    res = dict(res)
    res.setdefault("url", url)
    res["direct"] = method == "direct"
    res["ats"] = ats
    res["application_method"] = method
    res["match_status"] = target.get("outcome")
    res["resolved_via"] = target.get("method")
    res["vocab_status"] = to_vocab_status(res)
    return res
