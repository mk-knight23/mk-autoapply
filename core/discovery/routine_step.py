"""Daily routine step: browserless shared discovery for the canonical ATS board list.

Wires the discovery stack into the routine:
  * reads the public ATS board slugs from config (``ats_boards.{greenhouse,lever,ashby}``);
  * runs ``DiscoveryManager`` with providers whose dispatchers admit work only while the
    shared ``ResourceGovernor.allows_new_discovery()`` says so;
  * **dry-run by default** — public board JSON is fetched and validated, but nothing is
    written to the shared catalog unless ``apply=True``;
  * with ``apply=True`` ingests validated/deduped jobs into the canonical registry's
    ``shared_jobs`` catalog; with ``distribute=True`` also pushes role-matching jobs to
    un-stopped candidates (existing STOP/paused guards apply);
  * respects STOP/PAUSE files in the repo root (never discovers while the campaign is stopped);
  * records a JSON report under ``logs/discovery/`` and a decision log line.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable

ROOT_DIR = Path(__file__).resolve().parents[2]

ATS_FAMILIES: tuple[str, ...] = ("greenhouse", "lever", "ashby")


def load_ats_boards(
    config_path: str | Path,
    *,
    families: tuple[str, ...] | list[str] = ATS_FAMILIES,
    max_boards: int | None = None,
) -> list[dict[str, str]]:
    """Read public ATS board slugs from a config YAML into provider board spec dicts."""
    import yaml

    path = Path(config_path)
    if not path.is_file():
        return []
    try:
        cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return []
    ats_cfg = cfg.get("ats_boards") or {}
    boards: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for family in families:
        fam = str(family).strip().lower()
        if fam not in ATS_FAMILIES:
            continue
        for slug in ats_cfg.get(fam) or []:
            s = str(slug).strip().lower()
            if not s or (fam, s) in seen:
                continue
            seen.add((fam, s))
            boards.append({"ats": fam, "slug": s})
            if max_boards and len(boards) >= int(max_boards):
                return boards
    return boards


def governor_admission(governor: Any) -> Callable[[], bool]:
    """Admission callback backed by the shared resource governor (samples at most per poll interval)."""

    def _allowed() -> bool:
        try:
            governor.sample()
            return bool(governor.allows_new_discovery())
        except Exception:
            return True  # governor failure must not deadlock discovery

    return _allowed


def governor_capacity(governor: Any) -> Callable[[int], int] | None:
    """Engine-capacity callback for lightweight workers (``ResourceGovernor.engine_limit``).

    Returns None when the governor does not expose ``engine_limit`` (older fakes/tests) so the
    provider keeps its static concurrency cap. Errors fall back to the requested base.
    """
    if governor is None or not hasattr(governor, "engine_limit"):
        return None

    def _cap(base: int) -> int:
        try:
            governor.sample()
            return int(governor.engine_limit(int(base)))
        except Exception:
            return int(base)

    return _cap


def _summarize_jobs(jobs: list[Any]) -> dict[str, Any]:
    by_ats: dict[str, int] = {}
    remote = 0
    for job in jobs:
        ats = str(getattr(job, "ats_provider", "") or "unknown")
        by_ats[ats] = by_ats.get(ats, 0) + 1
        if getattr(job, "remote_eligible", False):
            remote += 1
    return {"by_ats": by_ats, "remote": remote}


def run_browserless_discovery(
    *,
    root: str | Path | None = None,
    config_path: str | Path | None = None,
    data_root: str | Path | None = None,
    apply: bool = False,
    distribute: bool = False,
    max_boards: int | None = None,
    titles: str = "all",
    families: tuple[str, ...] | list[str] = ATS_FAMILIES,
    max_items: int = 5000,
    governor: Any = None,
    manager: Any = None,
    registry: Any = None,
    browser_fallback: bool = True,
    max_fallback_boards: int = 8,
    allow_local: bool = False,
    browser_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one browserless ATS-board discovery pass (dry-run unless ``apply``).

    After the official-API pass, boards that produced zero jobs (and any configured public
    JS ``ats_boards.career_pages``) are retried through ``DiscoveryManager`` with an
    ``html_listing`` request: static extraction first, then the qualified lightweight
    browser (Lightpanda). This is the production path that gives lightweight engines real
    campaign discovery work. Disable with ``browser_fallback=False`` or
    ``MK_DISCOVERY_BROWSER_FALLBACK=0``.
    """
    started = time.time()
    root_path = Path(root) if root else ROOT_DIR
    if os.environ.get("MK_DISCOVERY_BROWSER_FALLBACK", "").strip().lower() in {"0", "false", "no", "off"}:
        browser_fallback = False
    report: dict[str, Any] = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "dry_run": not bool(apply),
        "apply": bool(apply),
        "distribute": bool(distribute and apply),
        "root": str(root_path),
    }
    for marker in ("STOP", "PAUSE"):
        if (root_path / marker).exists():
            report["skipped"] = f"{marker.lower()}_file_present"
            return report

    cfg_path = Path(config_path) if config_path else (root_path / "config.yaml")
    boards = load_ats_boards(cfg_path, families=families, max_boards=max_boards)
    report["config"] = str(cfg_path)
    report["boards"] = len(boards)
    if not boards:
        report["error"] = "no_ats_boards_configured"
        return report

    if governor is None:
        try:
            from core.orchestration.resources import ResourceGovernor

            governor = ResourceGovernor()
            governor.sample(force=True)
        except Exception:
            governor = None
    admission = governor_admission(governor) if governor is not None else None
    capacity = governor_capacity(governor) if governor is not None else None
    report["governor"] = getattr(governor, "state", "unknown") if governor is not None else "unavailable"

    if manager is None:
        from core.discovery.manager import DiscoveryManager
        from core.discovery.providers.registry import ProviderRegistry

        manager = DiscoveryManager(
            ProviderRegistry(admission=admission, capacity=capacity),
            decision_log=root_path / "logs" / "discovery" / "decisions.jsonl",
        )

    from core.discovery.providers.base import DiscoveryRequest

    request = DiscoveryRequest(
        kind="ats_boards",
        boards=boards,
        title_keywords=None if str(titles).lower() != "all" else [],
        max_items=int(max_items),
        extra={"all_titles": str(titles).lower() == "all"},
    )

    result, decision = manager.discover(request)
    jobs = list(getattr(result, "jobs", []) or [])
    report.update({
        "provider": getattr(result, "provider", ""),
        "jobs": len(jobs),
        "errors": list(getattr(result, "errors", []) or [])[:20],
        "error_count": len(getattr(result, "errors", []) or []),
        "decision": decision,
        "elapsed_sec": round(time.time() - started, 3),
        **_summarize_jobs(jobs),
    })

    # ---- browser-backed fallback: JS-rendered boards / public career pages -----------------
    if browser_fallback:
        try:
            from core.discovery import browser_fallback as bfb

            boards_empty = bfb.empty_boards(result)
            career_pages = bfb.career_pages_from_config(cfg_path)
            if boards_empty or career_pages:
                fb = bfb.run_browser_fallback(
                    manager,
                    boards=boards_empty,
                    career_pages=career_pages,
                    max_boards=max_fallback_boards,
                    allow_local=allow_local,
                    all_titles=str(titles).lower() == "all",
                    root=root_path,
                    config=browser_config,
                )
                fb_jobs = list(fb.pop("jobs", []) or [])
                if fb_jobs:
                    known = {j.job_key for j in jobs}
                    added = [j for j in fb_jobs if j.job_key not in known]
                    jobs.extend(added)
                    fb["jobs_added"] = len(added)
                else:
                    fb["jobs_added"] = 0
                report["browser_fallback"] = fb
                report["jobs"] = len(jobs)
                report["by_ats"] = _summarize_jobs(jobs)["by_ats"]
                report["remote"] = _summarize_jobs(jobs)["remote"]
        except Exception as exc:  # noqa: BLE001 - fallback is additive; never break the routine
            report["browser_fallback"] = {"enabled": True, "error": f"{type(exc).__name__}: {exc}"[:200]}

    if apply and jobs:
        try:
            from core.candidates.storage import CandidateRegistry
            from core.discovery import catalog as discovery_catalog

            candidate_registry = registry
            if candidate_registry is None:
                target_root = Path(data_root).expanduser() if data_root else (Path.home() / "mk-autoapply-data")
                candidate_registry = CandidateRegistry(data_dir=target_root, repo_root=root_path)
                report["data_root"] = str(target_root)
            report["catalog"] = discovery_catalog.ingest_jobs(
                candidate_registry, jobs, provider=str(getattr(result, "provider", "") or "official_ats"),
                run_stats=getattr(result, "stats", {}) or {},
            )
            if distribute:
                from core.candidates.discovery_store import distribute_shared_jobs

                report["distribution"] = distribute_shared_jobs(candidate_registry)
        except Exception as exc:  # noqa: BLE001 - reporting must survive catalog errors
            report["catalog_error"] = f"{type(exc).__name__}: {exc}"[:300]

    try:
        out_dir = root_path / "logs" / "discovery"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"browserless-{time.strftime('%Y%m%d-%H%M%S')}.json"
        out_file.write_text(json.dumps(report, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
        report["report_file"] = str(out_file)
    except OSError:
        pass
    report["elapsed_sec"] = round(time.time() - started, 3)
    return report


def summary_line(report: dict[str, Any]) -> str:
    """One-line human summary for routine/maintenance logs."""
    if report.get("skipped"):
        return f"skipped ({report['skipped']})"
    if report.get("error"):
        return f"error: {report['error']}"
    mode = "APPLIED" if report.get("apply") else "DRY-RUN"
    line = (f"{mode} boards={report.get('boards', 0)} jobs={report.get('jobs', 0)} "
            f"provider={report.get('provider', '?')} errors={report.get('error_count', 0)} "
            f"governor={report.get('governor', '?')} elapsed={report.get('elapsed_sec', 0)}s")
    fb = report.get("browser_fallback") or {}
    if fb:
        line += f" js_fallback={fb.get('jobs_added', 0)}/{fb.get('requests_attempted', 0)}"
    cat = report.get("catalog") or {}
    if cat:
        line += f" new={cat.get('new', 0)} dupes={cat.get('duplicates_removed', 0)}"
    return line


if __name__ == "__main__":  # pragma: no cover - thin CLI convenience
    print(json.dumps(run_browserless_discovery(apply=False), indent=2, default=str))
    sys.exit(0)
