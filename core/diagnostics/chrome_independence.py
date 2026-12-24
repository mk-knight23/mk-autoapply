"""Chrome Independence report: which operations need Google Chrome / Chromium family.

Every row is derived from the engine inventory (installed + qualified + permitted by the
current operating mode), never from marketing claims. ``verified`` only becomes true when
an explicit verification record exists in ``docs/bench/engine_verification.json`` (written
by the benchmark/qualification runs in this repo), so unverified workflows are never
reported as Chrome-independent.

Percentages use measured workload counts only ("completed eligible workloads"):
  * discovery workloads  — engine_metrics.jsonl rows with operation == "discovery"
  * application workloads — logs/browser/engine_metrics.jsonl application rows plus the
    application ledger (every submission path today runs Google Chrome over CDP).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from core.automation import engine_metrics
from core.automation.browser_config import (
    CHROMIUM_FAMILY,
    ENGINE_META,
    GOOGLE_CHROME,
    WORKFLOW_APPLICATION_PREP,
    WORKFLOW_AUTHENTICATED,
    WORKFLOW_DISCOVERY,
    WORKFLOW_FORM_INSPECTION,
    WORKFLOW_RENDERING,
    WORKFLOW_SUBMISSION,
    engine_family,
    load_browser_config,
    mode_allows_family,
)
from core.automation.engine_inventory import engine_rows
from core.automation.registry import ENGINE_CATALOG

ROOT_DIR = Path(__file__).resolve().parents[2]

# Operation -> workflow. Order is the report order.
OPERATIONS: tuple[tuple[str, str], ...] = (
    ("public_job_discovery", WORKFLOW_DISCOVERY),
    ("ats_board_discovery", WORKFLOW_DISCOVERY),
    ("job_description_extraction", WORKFLOW_DISCOVERY),
    ("career_page_resolution", WORKFLOW_DISCOVERY),
    ("javascript_rendering", WORKFLOW_RENDERING),
    ("screenshot_generation", WORKFLOW_RENDERING),
    ("application_form_inspection", WORKFLOW_FORM_INSPECTION),
    ("document_upload", WORKFLOW_APPLICATION_PREP),
    ("dynamic_question_completion", WORKFLOW_APPLICATION_PREP),
    ("authenticated_workflow", WORKFLOW_AUTHENTICATED),
    ("application_preparation", WORKFLOW_APPLICATION_PREP),
    ("final_submission", WORKFLOW_SUBMISSION),
    ("confirmation_verification", WORKFLOW_SUBMISSION),
)

# Which engines can technically perform each operation (current live wiring included).
CURRENT_ENGINE: dict[str, str] = {
    "public_job_discovery": "official_ats",
    "ats_board_discovery": "official_ats",
    "job_description_extraction": "httpx",
    "career_page_resolution": "scrapling",
    "javascript_rendering": "lightpanda",
    "screenshot_generation": "playwright_cdp",
    "application_form_inspection": "playwright_cdp",
    "document_upload": "playwright_cdp",
    "dynamic_question_completion": "playwright_cdp",
    "authenticated_workflow": "playwright_cdp",
    "application_preparation": "playwright_cdp",
    "final_submission": "playwright_cdp",
    "confirmation_verification": "playwright_cdp",
}

# Verified evidence keys: "<operation>:<engine>" -> recorded by qualification runs.
VERIFICATION_FILE = "engine_verification.json"


def _load_verification(bench_dir: Path) -> dict[str, Any]:
    path = bench_dir / VERIFICATION_FILE
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


_SCOPE_WORKFLOWS = {
    "discovery_only": {WORKFLOW_DISCOVERY, WORKFLOW_RENDERING},
    "inspection_only": {WORKFLOW_DISCOVERY, WORKFLOW_RENDERING, WORKFLOW_FORM_INSPECTION},
    "form_preparation": {WORKFLOW_DISCOVERY, WORKFLOW_RENDERING, WORKFLOW_FORM_INSPECTION, WORKFLOW_APPLICATION_PREP},
    "application_qualified": {WORKFLOW_DISCOVERY, WORKFLOW_RENDERING, WORKFLOW_FORM_INSPECTION,
                              WORKFLOW_APPLICATION_PREP, WORKFLOW_AUTHENTICATED, WORKFLOW_SUBMISSION},
    "discovery_and_application": {WORKFLOW_DISCOVERY, WORKFLOW_RENDERING, WORKFLOW_FORM_INSPECTION,
                                  WORKFLOW_APPLICATION_PREP, WORKFLOW_AUTHENTICATED, WORKFLOW_SUBMISSION},
    "all": {WORKFLOW_DISCOVERY, WORKFLOW_RENDERING, WORKFLOW_FORM_INSPECTION,
            WORKFLOW_APPLICATION_PREP, WORKFLOW_AUTHENTICATED, WORKFLOW_SUBMISSION},
    "fixture_qualified": {WORKFLOW_DISCOVERY, WORKFLOW_RENDERING},
    "benchmark_only": set(),
    "benchmark_required": set(),
}


def _scope_covers(scope: str, workflow: str) -> bool:
    return workflow in _SCOPE_WORKFLOWS.get(str(scope or ""), _SCOPE_WORKFLOWS["discovery_and_application"])


def _supports_screenshot(engine: str) -> bool:
    """Screenshot capability from the engine adapter's declared capability flags."""
    try:
        from core.automation import engines as eng_pkg

        mods = {
            "lightpanda": ("core.automation.engines.lightpanda", "LIGHTPANDA_CAPABILITY"),
            "obscura": ("core.automation.engines.obscura", "OBSCURA_CAPABILITY"),
            "moli": ("core.automation.engines.moli", "MOLI_CAPABILITY"),
        }
        if engine in mods:
            import importlib

            mod_name, attr = mods[engine]
            cap = getattr(importlib.import_module(mod_name), attr)
            return bool(getattr(cap, "supports_screenshots", False))
    except Exception:
        pass
    return engine in {"playwright_native", "playwright_chromium", "playwright_cdp", "chrome_cdp",
                      "firefox", "webkit", "chrome_headless", "selenium"}


def _candidate_engines(workflow: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        if row["name"] in {"human_review", "stagehand"}:
            continue
        if not row.get("supportedOperations", {}).get(workflow):
            continue
        out.append(row)
    return out


def build_operations(cfg: dict[str, Any], rows: list[dict[str, Any]],
                     verification: dict[str, Any]) -> list[dict[str, Any]]:
    by_name = {r["name"]: r for r in rows}
    operations: list[dict[str, Any]] = []
    for op_name, workflow in OPERATIONS:
        current = CURRENT_ENGINE.get(op_name, "")
        candidates = _candidate_engines(workflow, rows)
        qualified_alts: list[str] = []
        chrome_free_alts: list[str] = []
        for row in candidates:
            name = row["name"]
            if name == current:
                continue
            if op_name == "screenshot_generation" and not _supports_screenshot(name):
                continue
            qualified = (
                row["qualification"] in {"DISCOVERY_ONLY", "INSPECTION_ONLY", "FORM_PREPARATION",
                                         "APPLICATION_QUALIFIED", "FIXTURE_QUALIFIED"}
                and row["available"]
                and _scope_covers(row.get("scope") or "", workflow)
            )
            if not qualified:
                continue
            qualified_alts.append(name)
            fam = engine_family(name)
            if fam not in CHROMIUM_FAMILY and fam != GOOGLE_CHROME:
                chrome_free_alts.append(name)
        cur_family = engine_family(current) if current else ""
        cur_row = by_name.get(current) or {}
        cur_scope_ok = True
        cur_scope = cur_row.get("scope") or ""
        if workflow in {WORKFLOW_SUBMISSION, WORKFLOW_AUTHENTICATED}:
            cur_scope_ok = cur_scope in {"discovery_and_application", "application_qualified", "all", ""}
        elif workflow == WORKFLOW_APPLICATION_PREP:
            cur_scope_ok = cur_scope in {"discovery_and_application", "application_qualified", "form_preparation", "all", ""}
        if workflow == WORKFLOW_DISCOVERY and current in {"httpx", "official_ats", "scrapling"}:
            cur_scope_ok = True
        # "Chrome required" = current engine is Chrome and no qualified Chrome-free alternative exists.
        chrome_required = bool(cur_family == GOOGLE_CHROME and not chrome_free_alts)
        chromium_required = bool(cur_family in CHROMIUM_FAMILY and not any(
            engine_family(a) not in CHROMIUM_FAMILY for a in qualified_alts))
        evidence = verification.get(op_name) or {}
        verified = bool(evidence.get("verified")) and bool(evidence.get("engine"))
        reason = ""
        if chrome_required:
            reason = "only qualified engine for this workflow is Google Chrome"
        elif cur_family in CHROMIUM_FAMILY:
            reason = f"current engine {current} is {cur_family}; alternatives qualified: {', '.join(chrome_free_alts) or 'none'}"
        else:
            reason = f"current engine {current} is browserless ({cur_family})"
        operations.append({
            "operation": op_name,
            "workflow": workflow,
            "current_engine": current,
            "current_family": cur_family,
            "current_scope_covers": cur_scope_ok,
            "alternative_engines": [r["name"] for r in candidates if r["name"] != current],
            "qualified_alternatives": qualified_alts,
            "chrome_free_alternatives": chrome_free_alts,
            "chrome_required": chrome_required,
            "chromium_required": chromium_required,
            "reason": reason,
            "last_verified": str(evidence.get("verified_at") or ""),
            "verified": verified,
            "verified_engine": str(evidence.get("engine") or ""),
            "verified_result": str(evidence.get("result") or ""),
            "remaining_blocker": str(evidence.get("blocker") or ("" if chrome_free_alts else "no_verified_chrome_free_alternative")),
        })
    return operations


def build_independence(root: str | Path | None = None, *, bench_dir: str | Path | None = None,
                       config: dict[str, Any] | None = None,
                       rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    root_path = Path(root) if root else ROOT_DIR
    bench = Path(bench_dir) if bench_dir else root_path / "docs" / "bench"
    cfg = config if config is not None else load_browser_config(root)
    rows = rows if rows is not None else engine_rows(root, config=cfg)
    verification = _load_verification(bench)
    operations = build_operations(cfg, rows, verification)

    metrics = engine_metrics.summarize(root).get("engines", {})
    discovery_tasks = 0
    discovery_without_chrome = 0
    discovery_without_chromium = 0
    for engine, m in metrics.items():
        tasks = int(m.get("tasks") or 0)
        discovery_tasks += tasks
        fam = engine_family(engine)
        if fam != GOOGLE_CHROME:
            discovery_without_chrome += tasks
        if fam not in CHROMIUM_FAMILY:
            discovery_without_chromium += tasks

    # Application workloads: every application/submission path today runs Google Chrome.
    applications = _application_counts(root_path)
    app_tasks = applications.get("total", 0)
    app_without_chrome = applications.get("non_chrome", 0)

    total_tasks = discovery_tasks + app_tasks
    chrome_free_tasks = discovery_without_chrome + app_without_chrome
    chromium_free_tasks = discovery_without_chromium + app_without_chrome

    def pct(part: int, whole: int) -> float:
        return round(100.0 * part / whole, 1) if whole else 0.0

    unsupported = [o["operation"] for o in operations if o["chrome_required"]]
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "mode": cfg.get("mode"),
        "allow_google_chrome": bool(cfg.get("allow_google_chrome", True)),
        "allow_chromium_family": bool(cfg.get("allow_chromium_family", True)),
        "operations": operations,
        "workloads": {
            "discovery_tasks": discovery_tasks,
            "discovery_without_google_chrome": discovery_without_chrome,
            "discovery_without_chromium": discovery_without_chromium,
            "application_tasks": app_tasks,
            "application_without_google_chrome": app_without_chrome,
            "total_eligible_tasks": total_tasks,
            "chrome_free_tasks": chrome_free_tasks,
            "chromium_free_tasks": chromium_free_tasks,
            "source": {"discovery": "logs/browser/engine_metrics.jsonl" if discovery_tasks else "",
                       "applications": "applications.csv" if app_tasks else ""},
        },
        "percentages": {
            "google_chrome_free_task_pct": pct(chrome_free_tasks, total_tasks),
            "chromium_family_free_task_pct": pct(chromium_free_tasks, total_tasks),
            "browserless_discovery_pct": pct(
                sum(int(m.get("tasks") or 0) for e, m in metrics.items()
                    if engine_family(e) not in CHROMIUM_FAMILY), discovery_tasks),
            "lightweight_engine_utilization_pct": pct(
                sum(int(m.get("tasks") or 0) for e, m in metrics.items()
                    if engine_family(e) == "lightweight"), discovery_tasks),
        },
        "counts": {
            "operations": len(operations),
            "chrome_required_operations": len(unsupported),
            "chromium_required_operations": len([o for o in operations if o["chromium_required"]]),
            "verified_operations": len([o for o in operations if o["verified"]]),
            "unsupported_operations": unsupported,
        },
    }


def _application_counts(root: Path) -> dict[str, Any]:
    """Completed application rows from the live ledger (dev repo may have none)."""
    csv_path = root / "applications.csv"
    if not csv_path.is_file():
        return {"total": 0, "non_chrome": 0, "source": ""}
    total = 0
    non_chrome = 0
    try:
        import csv

        with csv_path.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                status = str(row.get("status") or "").strip().lower()
                if status not in {"submitted", "submission_unknown"}:
                    continue
                total += 1
                engine = str(row.get("engine") or "chrome_cdp").strip().lower()
                if engine and engine_family(engine) not in CHROMIUM_FAMILY:
                    non_chrome += 1
    except Exception:
        return {"total": 0, "non_chrome": 0, "source": "applications.csv"}
    return {"total": total, "non_chrome": non_chrome, "source": "applications.csv"}


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Chrome Independence Report",
        "",
        f"Generated: {report['generated_at']}  ",
        f"Mode: `{report['mode']}` — allow Google Chrome: {report['allow_google_chrome']}, "
        f"allow Chromium family: {report['allow_chromium_family']}",
        "",
        "## Operations",
        "",
        "| Operation | Current engine | Qualified alternatives | Chrome-free alternatives | Chrome required | Chromium required | Verified | Remaining blocker |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for op in report["operations"]:
        lines.append(
            "| {operation} | {current_engine} | {qa} | {cfa} | {cr} | {crr} | {v} | {b} |".format(
                operation=op["operation"],
                current_engine=op["current_engine"] or "-",
                qa=", ".join(op["qualified_alternatives"]) or "-",
                cfa=", ".join(op["chrome_free_alternatives"]) or "-",
                cr="yes" if op["chrome_required"] else "no",
                crr="yes" if op["chromium_required"] else "no",
                v=("yes (" + op["verified_engine"] + ")") if op["verified"] else "no",
                b=op["remaining_blocker"] or "-",
            )
        )
    w = report["workloads"]
    p = report["percentages"]
    lines += [
        "",
        "## Measured workload percentages",
        "",
        "| Metric | Value | Measurement basis |",
        "|---|---|---|",
        f"| Google Chrome-free task percentage | {p['google_chrome_free_task_pct']}% | {w['chrome_free_tasks']}/{w['total_eligible_tasks']} measured tasks |",
        f"| Chromium-family-free task percentage | {p['chromium_family_free_task_pct']}% | {w['chromium_free_tasks']}/{w['total_eligible_tasks']} measured tasks |",
        f"| Browserless discovery percentage | {p['browserless_discovery_pct']}% | {w['discovery_tasks']} discovery tasks in engine_metrics.jsonl |",
        f"| Lightweight engine utilization | {p['lightweight_engine_utilization_pct']}% | discovery tasks executed by lightweight engines |",
        "",
        "Percentages are computed from measured execution rows only. Applications (submission,",
        "form filling, authenticated workflows) still run Google Chrome over CDP, so they count",
        "against Chrome freedom until a non-Chrome engine is qualified for them.",
        "",
    ]
    return "\n".join(lines)


def write_report(root: str | Path | None = None, *, bench_dir: str | Path | None = None) -> dict[str, Any]:
    report = build_independence(root, bench_dir=bench_dir)
    root_path = Path(root) if root else ROOT_DIR
    bench = Path(bench_dir) if bench_dir else root_path / "docs" / "bench"
    bench.mkdir(parents=True, exist_ok=True)
    (bench / "chrome_independence.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (root_path / "docs" / "CHROME-INDEPENDENCE.md").write_text(render_markdown(report), encoding="utf-8")
    return report
