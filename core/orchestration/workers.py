"""Worker registry for the parallel campaign supervisor (12 logical workers)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

APPLY_KIND = "apply"
DISCOVERY_KIND = "discovery"
RECONCILE_KIND = "reconcile"

DEFAULT_APPLY_PRIORITY = [
    "ats-greenhouse",
    "ats-ashby",
    "ats-lever",
    "ziprecruiter",
    "mygreenhouse",
    "wellfound",
]

DEFAULT_TARGET_KEYS = {
    "ziprecruiter": "ziprecruiter",
    "mygreenhouse": "mygreenhouse",
    "ats-greenhouse": "ats_greenhouse",
    "ats-lever": "ats_lever",
    "ats-ashby": "ats_ashby",
    "wellfound": "wellfound",
}


@dataclass(frozen=True)
class WorkerSpec:
    id: str
    label: str
    kind: str
    platform: str
    argv: tuple[str, ...]
    uses_browser: bool = False
    supported: bool = True
    env: dict[str, str] = field(default_factory=dict)
    target: int | None = None
    note: str = ""


def _with_target(argv: list[str], target: int | None) -> tuple[str, ...]:
    if target is not None and target > 0:
        argv = [*argv, "--target-sent", str(target)]
    return tuple(argv)


def build_workers(
    config: dict[str, Any] | None,
    *,
    candidate: str = "MK-0001",
    config_path: str = "config.yaml",
    send: bool = True,
    targets: dict[str, int] | None = None,
    reconcile_argv: tuple[str, ...] | None = None,
) -> list[WorkerSpec]:
    """Return all logical workers with concrete commands for this campaign."""
    exec_cfg = (config or {}).get("execution") or {}
    resolved_targets: dict[str, int] = {}
    for wid, key in DEFAULT_TARGET_KEYS.items():
        raw = (targets or {}).get(key, exec_cfg.get("targets", {}).get(key))
        if raw is not None and str(raw).isdigit():
            resolved_targets[wid] = int(raw)
    cfg = [str(config_path), "--candidate", candidate]

    def run_py(platform: str, *, extra: list[str] | None = None) -> tuple[str, ...]:
        argv = ["scripts/run.py", "--platform", platform, "--config", *cfg]
        if extra:
            argv.extend(extra)
        if send:
            argv.append("--send")
        return tuple(argv)

    def apply(argv: list[str], wid: str) -> tuple[str, ...]:
        return _with_target(argv, resolved_targets.get(wid))

    workers: list[WorkerSpec] = []

    workers.append(WorkerSpec(
        id="ziprecruiter", label="ZipRecruiter", kind=APPLY_KIND, platform="ziprecruiter",
        argv=apply(list(run_py("ziprecruiter")), "ziprecruiter"), uses_browser=True,
        target=resolved_targets.get("ziprecruiter"),
    ))
    workers.append(WorkerSpec(
        id="mygreenhouse", label="MyGreenhouse", kind=APPLY_KIND, platform="mygreenhouse",
        argv=apply(list(run_py("mygreenhouse")), "mygreenhouse"), uses_browser=True,
        target=resolved_targets.get("mygreenhouse"),
    ))
    for family in ("greenhouse", "lever", "ashby"):
        wid = f"ats-{family}"
        argv = [
            "scripts/ops/ats_family_worker.py", "--family", family,
            "--config", str(config_path), "--candidate", candidate,
        ]
        if send:
            argv.append("--send")
        workers.append(WorkerSpec(
            id=wid, label=f"{family.title()} boards", kind=APPLY_KIND, platform="ats",
            argv=apply(argv, wid), uses_browser=True,
            env={"MK_ELIGIBILITY_SKIP": "1"}, target=resolved_targets.get(wid),
            note="scrapes public ATS boards for this family then applies from the family queue",
        ))
    workers.append(WorkerSpec(
        id="wellfound", label="Wellfound", kind=APPLY_KIND, platform="wellfound",
        argv=apply(list(run_py("wellfound")), "wellfound"), uses_browser=True,
        target=resolved_targets.get("wellfound"),
    ))

    # Discovery workers never submit: no --send.
    def discovery(platform: str) -> tuple[str, ...]:
        return ("scripts/run.py", "--platform", platform, "--config", *cfg)

    workers.append(WorkerSpec(
        id="indeed-discovery", label="Indeed discovery (assisted-only)", kind=DISCOVERY_KIND,
        platform="indeed", argv=discovery("indeed"), uses_browser=True,
        note="dry-run discovery only; Indeed Apply stays manual/assisted",
    ))
    workers.append(WorkerSpec(
        id="simplyhired-discovery", label="SimplyHired discovery", kind=DISCOVERY_KIND,
        platform="simplyhired", argv=discovery("simplyhired"), uses_browser=True,
        note="discovery queues + employer/Indeed handoff, no submission",
    ))
    workers.append(WorkerSpec(
        id="hiringcafe-discovery", label="HiringCafe discovery", kind=DISCOVERY_KIND,
        platform="hiringcafe", argv=discovery("hiringcafe"), uses_browser=False,
        note="official MCP discovery endpoint, queues only",
    ))
    workers.append(WorkerSpec(
        id="googlejobs-discovery", label="Google Jobs discovery", kind=DISCOVERY_KIND,
        platform="google_jobs", argv=(), uses_browser=False, supported=False,
        note="no permitted standalone discovery adapter found; left unsupported",
    ))
    workers.append(WorkerSpec(
        id="direct-career-discovery", label="Direct employer career discovery", kind=DISCOVERY_KIND,
        platform="direct", argv=(), uses_browser=False, supported=False,
        note="employer-direct resolver exists inline (core/direct); no standalone discovery CLI yet",
    ))

    if reconcile_argv is None:
        reconcile_argv = (
            "scripts/ops/reconcile_worker.py", "--ledger", "applications.csv",
            "--evidence-index", "logs/evidence/index.jsonl", "--out", "STATUS.md",
        )
    workers.append(WorkerSpec(
        id="reconciliation", label="Reconciliation", kind=RECONCILE_KIND,
        platform="reconcile", argv=tuple(reconcile_argv), uses_browser=False,
        note="periodic read-only reconciliation report",
    ))
    return workers


def ordered_apply_workers(workers: list[WorkerSpec], priority: list[str] | None = None) -> list[WorkerSpec]:
    """Apply workers ordered by explicit priority, then by declaration order."""
    wanted = list(priority or DEFAULT_APPLY_PRIORITY)
    order = {wid: idx for idx, wid in enumerate(wanted)}
    applies = [w for w in workers if w.kind == APPLY_KIND]
    return sorted(applies, key=lambda w: (order.get(w.id, len(order)), workers.index(w)))
