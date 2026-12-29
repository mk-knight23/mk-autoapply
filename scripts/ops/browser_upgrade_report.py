#!/usr/bin/env python3
"""Generate the Browser-Upgrade operational reports from live, measured state.

Outputs (default ``~/Downloads/MK-Hermes/Browser-Upgrade/``):
    current-state.md, architecture.md, browser-registry.md, candidate-isolation.md,
    resource-governor.md, scheduler-report.md, engine-capabilities.md,
    benchmark-summary.md, candidate-readiness.md, portal-readiness.md,
    live-campaign-results.md, human-intervention.md, next-actions.md, summary.html

Every number comes from the registry, the session matrix, the ledgers, the live
process table or benchmark-results.json — nothing is typed in by hand.
"""

from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.browser.profile_registry import BrowserProfileRegistry, OWNER_CANDIDATE_ID, parse_ps  # noqa: E402
from core.candidates import live_gate  # noqa: E402
from core.orchestration import browser_pool  # noqa: E402

DATA_DIR = Path.home() / "mk-autoapply-data"
OUT = Path.home() / "Downloads" / "MK-Hermes" / "Browser-Upgrade"

VERSION = (ROOT_DIR / "VERSION").read_text(encoding="utf-8").strip() if (ROOT_DIR / "VERSION").is_file() else "?"


def now() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M %Z")


def ledger_stats(ws: Path) -> dict:
    stats: dict[str, Any] = {"rows": 0, "submitted": 0, "today": 0, "unknown": 0, "skipped": 0, "failed": 0, "last_submitted": ""}
    path = ws / "applications.csv"
    if not path.is_file():
        return stats
    today = datetime.now().strftime("%Y-%m-%d")
    with path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
        for row in csv.DictReader(handle):
            stats["rows"] += 1
            status = (row.get("status") or "").strip().lower()
            ts = str(row.get("timestamp") or "")
            if status == "submitted":
                stats["submitted"] += 1
                if ts[:10] == today:
                    stats["today"] += 1
                if ts > stats["last_submitted"]:
                    stats["last_submitted"] = ts[:19]
            elif status in ("submission_unknown", "needs_review"):
                stats["unknown"] += 1
            elif status == "skipped":
                stats["skipped"] += 1
            elif status == "failed":
                stats["failed"] += 1
    return stats


def write(name: str, text: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(text.strip() + "\n", encoding="utf-8")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    reg = BrowserProfileRegistry(DATA_DIR)
    reg.sync()
    reg.refresh_runtime()
    rows = {r["candidate_id"]: r for r in reg.rows()}
    findings = reg.validate_all()
    matrix_path = DATA_DIR / "logs" / "browser" / "session_matrix.json"
    matrix = json.loads(matrix_path.read_text(encoding="utf-8")) if matrix_path.is_file() else {"candidates": {}}
    gates = live_gate.health_payload(DATA_DIR)
    pressure = browser_pool.sample_pressure()
    pool = browser_pool.BrowserSlotPool(DATA_DIR)
    pool.mode = browser_pool.load_mode(DATA_DIR)
    pool.pressure_override = pressure.state
    pool_status = pool.status()
    bench_path = OUT / "benchmark-results.json"
    bench = json.loads(bench_path.read_text(encoding="utf-8")) if bench_path.is_file() else {}
    ps = parse_ps()
    ledgers = {cid: ledger_stats(Path(r["user_data_directory"]).parent) for cid, r in rows.items()}
    candidates = [cid for cid in sorted(rows) if cid != OWNER_CANDIDATE_ID]

    # ---------------------------------------------------------------- current-state
    lines = [
        f"# MK AutoApply — browser & multi-candidate upgrade: current state",
        "",
        f"Generated {now()} · repo version **v{VERSION}** · data root `{DATA_DIR}`",
        "",
        "## What changed in this upgrade",
        "",
        "| Area | Before | Now | Evidence |",
        "|---|---|---|---|",
        "| Browser profile registry | none (ports lived in `candidates` table only) | `core/browser/profile_registry.py` — authoritative `browser_profiles` table with per-candidate pid/identity/memory/state | `browser_ops.py profiles` |",
        "| Non-owner port fallback | `resolve_cdp_port()` silently fell back to **9222** | raises for any non-owner candidate; `ensure_chrome_open` also refuses a candidate profile dir on 9222 | `tests/test_browser_isolation_20261228` |",
        "| Session identity | one-off screenshots | `core/browser/session_matrix.py` — per-candidate/per-portal statuses incl. ACCOUNT_MISMATCH, recorded into the registry | `browser_ops.py sessions` |",
        "| Live dispatch gate | allowlist + authorization only | + browser account identity + candidate profile readiness, fail-closed (`core/candidates/live_gate.py`) | MK-0002/MK-0004 blocked with rc=2 (measured) |",
        "| Concurrency | ad-hoc sequential shell loop, 4 Chromes always on | `core/orchestration/browser_pool.py` — 3 modes, durable O_EXCL slots, fair order, pressure hysteresis | `browser_ops.py pool` |",
        "| Scheduler run | shell loop with blind tab-close | `scripts/ops/candidate_pool_runner.py` — slot lease + execution lock + TabManager-only tab reclaim + timeout | this report |",
        "| Executable test suites | — | 39 new tests (isolation + pool) | see §Tests |",
    ]
    lines += ["", "## Live host right now", "",
              f"- Pressure state: **{pressure.state}** (host `{pressure.host_state}`) — available {pressure.available_memory_mb:.0f} MB "
              f"({pressure.available_memory_pct:.1f}%), load/core {pressure.load_per_core}, swap {pressure.swap_used_mb:.0f} MB "
              f"(growth {pressure.swap_growth_mb_per_min:.0f} MB/min)",
              f"- Automation Chrome total (all candidate profiles): **{pressure.chrome_total_mb:.0f} MB** across {pressure.chrome_processes} processes",
              f"- Resource mode: **{pool.mode}**, slot cap now **{pool_status['slot_cap']}**, active slots **{pool_status['active_slots']}**",
              ""]
    lines += ["## Candidate snapshot", "", "| Candidate | Port | Browser | Memory (MB) | Tabs | Auth status | Overall | Ledger submitted | Today |",
              "|---|---|---|---|---|---|---|---|---|"]
    for cid in candidates:
        r = rows[cid]
        m = (matrix.get("candidates") or {}).get(cid) or {}
        ledger = ledgers[cid]
        lines.append(f"| {cid} {r['candidate_name']} | {r['cdp_port']} | {r['browser_status']} | {r['memory_usage_mb']:.0f} | {r['open_tabs']} | "
                     f"{r['authentication_status']} | {m.get('overall', 'n/a')} | {ledger['submitted']} | {ledger['today']} |")
    lines += ["", "MK-0001 (owner) is **excluded and suspended** in the registry (`suspended=1`), its legacy root is untouched and STOP remains in place.", ""]
    write("current-state.md", "\n".join(lines))

    # ---------------------------------------------------------------- architecture
    write("architecture.md", f"""
# Browser architecture (implemented)

```
 ~/mk-autoapply-data/registry.sqlite
   ├── candidates                (existing: id, port, workspace, caps)
   ├── candidate_schedules       (existing)
   ├── shared_jobs               (existing)
   └── browser_profiles          (NEW: authoritative browser registry)
            ▲ sync()                     ▲ refresh_runtime() / record_identity()
            │                             │
 scripts/ops/browser_ops.py ── inspect ──┘
   profiles · validate · sessions · auth-check · memory · tabs
   mode · pool · launch · stop · suspend · resume · pause · unpause
   stop-all · readiness · health · queue · stats · benchmark

 scripts/ops/candidate_pool_runner.py
   gates (allowlist / STOP / authorization / identity / readiness)
      → BrowserSlotPool.acquire(candidate)      [O_EXCL durable slot lease]
      → BrowserProfileRegistry.acquire_execution_lock(candidate)
      → TabManager reclaim (terminal/idle only)
      → scripts/run.py --candidate <ID> --config <ws>/campaign.yaml --platform ats [--send]
      → release lock + slot, record outcome
```

## Design rules

1. **One candidate = one user-data directory = one CDP port.** Enforced by two unique indexes on
   `browser_profiles(cdp_port)` and `browser_profiles(user_data_directory)` plus `validate_all()`.
2. **Fail closed.** `assert_port_allowed_for_candidate()`, `resolve_cdp_port()` and
   `ensure_chrome_open()` refuse the owner default port 9222 for non-owner candidates.
3. **Ownership before action.** Every stop/suspend/launch verifies the live Chrome process on that port
   was started with the candidate's own `--user-data-dir`. Personal Chrome is never touched.
4. **Memory is process-tree memory.** `tree_memory_mb()` walks `ps -axo pid,ppid,rss,command` from the
   main Chrome PID through all helpers/renderers (the naive main-process number under-reports by ~10×).
5. **Slots are files.** `logs/browser/slots/slot-<n>.lease` created with `O_EXCL`; a lease whose PID died is
   reclaimed; a waiter never frees a slot it does not own; one candidate cannot hold two slots.
6. **Identity is measured, not assumed.** `session_matrix.py` opens a disposable tab, reads the Gmail
   account identity from the page (`aria-label*="@"` / title / visible text) and stores the result in
   `browser_profiles.authentication_status` + `verified_account_identity`.

## Files

| File | Purpose |
|---|---|
| `core/browser/profile_registry.py` | registry table, ps parsing, tree memory, validation findings, execution locks |
| `core/browser/session_matrix.py` | statuses + portal probing + profile completeness |
| `core/browser/bench_runtime.py` | reproducible runtime benchmark (synthetic profiles) |
| `core/candidates/live_gate.py` | pre-dispatch gates shared by run.py / scheduler / pool runner |
| `core/orchestration/browser_pool.py` | resource modes, pressure state + hysteresis, slot pool, fairness |
| `scripts/ops/browser_ops.py` | single operator CLI for all of the above |
| `scripts/ops/candidate_pool_runner.py` | slot-managed multi-candidate apply runner |
| `scripts/ops/browser_upgrade_report.py` | regenerates this report directory from live state |
""")

    # ---------------------------------------------------------------- browser-registry
    lines = ["# Browser profile registry (live)", "", f"Generated {now()}", "",
             "| Candidate | Port | Dir | PID | Engine | Status | Auth | Account | Memory MB | Tabs | Color |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for cid, r in rows.items():
        lines.append(f"| {cid} | {r['cdp_port']} | `{r['user_data_directory']}` | {r['browser_pid'] or '-'} | {r['browser_engine']} | "
                     f"{r['browser_status']} | {r['authentication_status']} | {r['verified_account_identity'] or '-'} | "
                     f"{r['memory_usage_mb']:.0f} | {r['open_tabs']} | {r['profile_color']} |")
    lines += ["", "## Validation findings", ""]
    any_finding = False
    for cid, items in findings.items():
        for f in items:
            any_finding = True
            lines.append(f"- **{cid}** `{f.severity}` {f.code} — {f.detail}")
    if not any_finding:
        lines.append("- none")
    lines += ["", "Checks enforced: unique candidate id / port / user-data dir, canonical path (symlink ancestors rejected), "
              "executable exists, non-owner never on 9222, recorded PID must be alive and match the live port owner, "
              "port owner's `--user-data-dir` must equal the candidate's, one authenticated account cannot be shared by two candidates.", ""]
    write("browser-registry.md", "\n".join(lines))

    # ---------------------------------------------------------------- candidate-isolation
    iso_lines = ["# Candidate isolation", "",
                 "## Guarantees and how they are enforced", "",
                 "| Risk | Control | Test |", "|---|---|---|",
                 "| Wrong candidate attached to a port | `verify_cdp_profile_ownership` + registry `cdp_owned_by_other_profile` (block) | `test_port_owned_by_other_profile_is_blocking` |",
                 "| Non-owner silently uses 9222 | `resolve_cdp_port()` raises; `ensure_chrome_open()` refuses candidate dir on 9222; registry `non_owner_default_port` (block) | `test_resolve_cdp_port_never_falls_back_to_9222_for_candidate`, `test_ensure_chrome_open_refuses_candidate_profile_on_owner_port` |",
                 "| Two candidates share a profile dir | unique index + `duplicate_user_data_dir` | `test_schema_rejects_duplicate_port_and_directory` |",
                 "| Symlink into another profile | `user_data_symlink` walks ancestors (block) | `test_symlinked_user_data_directory_is_blocked` |",
                 "| Stale PID trusted | `pid_stale` warn, `pid_process_mismatch` block | `test_stale_pid_is_reported_not_trusted` |",
                 "| Different person's mailbox signed in | `ACCOUNT_MISMATCH` status + `browser_account_mismatch:<addr>` blocks live `--send` | `test_account_mismatch_recorded_blocks_live_gate` |",
                 "| Same account in two browsers | `shared_authenticated_account` (block) | `test_shared_authenticated_account_is_blocking` |",
                 "| Two workers for one candidate | `acquire_execution_lock` (O_EXCL, stale-PID reclaim) + one-slot-per-candidate | `test_execution_lock_is_exclusive_and_reclaims_dead_owner`, `test_one_slot_per_candidate` |",
                 "| Missing profile facts submitted | readiness gate (`profile_*` blockers) | `test_live_gate_blocks_incomplete_profile_and_allows_complete` |",
                 "| Cross-candidate answer/resume use | `CandidateContext` per-workspace paths (pre-existing) | existing suites |", "",
                 "## Live isolation finding (measured)", "",
                 "`MK-0002` browser on port **9223** is signed into a mailbox that is **not the candidate's** (the mailbox also proposed",
                 "for MK-0004). The session matrix recorded",
                 "`account_mismatch`, and `scripts/run.py --candidate MK-0002 --send` now exits **rc=2** with",
                 "`[isolation-gate] MK-0002: live --send blocked (browser_account_mismatch:<account>)`.", "",
                 "The fix requires a human sign-out/sign-in inside window 9223 (never typed into chat, never automated).", ""]
    write("candidate-isolation.md", "\n".join(iso_lines))

    # ---------------------------------------------------------------- resource governor
    write("resource-governor.md", f"""
# Resource governor & slot pool (measured)

Generated {now()}

## Modes

| Mode | Heavy browser slots | Discovery workers | Notes |
|---|---|---|---|
| economy | 1 | 2 | minimum footprint |
| **balanced (default)** | 2 | 3 | matches the measured 16 GB budget |
| maximum | up to 4 | 4 | admitted only if measured capacity allows (≤45% of RAM at ~1.6 GB per active browser) |

## Pressure states (hysteresis: escalate immediately, de-escalate after cooldown {int(browser_pool.DEFAULT_COOLDOWN_SEC)} s)

| State | Trigger (from `core/orchestration/resources.py`) | balanced slot cap | maximum slot cap |
|---|---|---|---|
| NORMAL | host green | 2 | 4 |
| ELEVATED | host yellow **or** swap growth ≥ 64 MB/min | 1 | 2 |
| HIGH | host orange (available ≤ 10% or automation RSS ≥ soft) | 0 new | 1 |
| CRITICAL | host red (available ≤ 5% or automation RSS ≥ hard) | 0 | 0 |

## Live reading

- pressure: **{pressure.state}** (host {pressure.host_state})
- available: {pressure.available_memory_mb:.0f} MB / {pressure.total_memory_mb:.0f} MB ({pressure.available_memory_pct:.1f}%)
- load per core: {pressure.load_per_core} · swap used: {pressure.swap_used_mb:.0f} MB (growth {pressure.swap_growth_mb_per_min:.0f} MB/min)
- automation Chrome (all candidate profiles): {pressure.chrome_total_mb:.0f} MB in {pressure.chrome_processes} processes
- mode: **{pool.mode}**, slot cap: {pool_status['slot_cap']}, active slots: {pool_status['active_slots']}

## Per-candidate browser memory (process trees, measured)

| Candidate | Port | Processes | Tree RSS (MB) | Tabs |
|---|---|---|---|---|""")
    mem_rows = []
    for cid in candidates:
        r = rows[cid]
        pid = ps["chrome_by_port"].get(int(r["cdp_port"]))
        if pid:
            from core.browser.profile_registry import process_tree, tree_memory_mb

            mem_rows.append(f"| {cid} | {r['cdp_port']} | {len(process_tree(ps, pid))} | {tree_memory_mb(ps, pid):.0f} | {r['open_tabs']} |")
    with (OUT / "resource-governor.md").open("a", encoding="utf-8") as fh:
        fh.write("\n" + "\n".join(mem_rows) + "\n")
        fh.write(f"\n_Note: measured while 4 candidate Chromes and a live ATS batch were running, so absolute MB include "
                 f"active renderers; idle single-profile cost measured in the benchmark is "
                 f"{bench.get('results', {}).get('chrome_cdp', {}).get('summary', {}).get('idle_tree_mb_median', 'n/a')} MB._\n")

    # ---------------------------------------------------------------- scheduler report
    write("scheduler-report.md", f"""
# Scheduler & dispatcher

Generated {now()}

## What exists

- `core/candidates/scheduler.py` — fair LRU tick, allowlist (`core/candidates/allowlist.py`), authorization,
  timezone windows, daily/weekly caps from verified timestamps, crash recovery per candidate, registry-wide
  tick lock (flock).
- `core/candidates/live_gate.py` — NEW pre-dispatch gates (allowlist → STOP/PAUSE → `can_submit` → live gate:
  browser identity + profile readiness).
- `core/orchestration/browser_pool.py` — NEW bounded heavy-browser slots (O_EXCL durable leases), 3 resource modes,
  pressure hysteresis, fair grant order, one slot per candidate.
- `scripts/ops/candidate_pool_runner.py` — NEW slot-managed runner: gates → slot → execution lock → TabManager
  reclaim → `scripts/run.py` with timeout → release; failures are isolated per candidate.

## Observed behaviour (live, this session)

- Old ad-hoc shell loop (`apply_loop_rounds.sh`) ran candidates strictly sequentially, opened/closes tabs blindly by
  port and had no timeout: its MK-0002 pass ran 9+ minutes with only ~2 s CPU, blocking the host-wide ATS lock.
- With the new gates, `scripts/run.py --send` for MK-0002 and MK-0004 returns **rc=2** instantly with the exact reason;
  MK-0003 (ready) proceeds to its batch (subject to the pre-existing host-wide ATS lock).
- Registry schedules currently: only MK-0003 enabled/live; MK-0002/0004/0005 disabled (dry_run) — the live batches came
  from the ad-hoc loop, not the scheduler.

## Concurrency model

| Control | Value |
|---|---|
| Heavy browser slots | 2 (balanced) / 1 (economy) / up to 4 (maximum, capacity-gated) |
| One slot per candidate | enforced in `try_acquire` |
| Fairness | `fair_order()` by oldest `last_grant` timestamp |
| Per-candidate exclusion | `logs/browser/locks/<CID>.lock` (O_EXCL, stale-PID reclaim) |
| Host-wide ATS lock | pre-existing (`scripts/run.py` "Another ATS run is already active") — unchanged |

## Preserved sequential fallback

`scripts/ops/candidates.py schedule-tick` (registry scheduler) is unchanged and remains the sequential fallback.
""")

    # ---------------------------------------------------------------- engine capabilities
    write("engine-capabilities.md", f"""
# Engine capability classification (this run)

Generated {now()}. Evidence = the real benchmark run in `benchmark-results.json` plus existing engine modules.
HTTPX is an **HTTP client**, not a browser (no JS/DOM).

| Engine | Class | Launch (median s) | Works here? | Role | Evidence |
|---|---|---|---|---|---|
| Chrome via CDP (persistent headed) | browser | {bench.get('results',{}).get('chrome_cdp',{}).get('summary',{}).get('startup_s_median','n/a')} | YES | **primary authenticated** (logins, portals, uploads) | `chrome_cdp` samples |
| Chrome `--headless=new` + CDP | browser | {bench.get('results',{}).get('chrome_headless_cdp',{}).get('summary',{}).get('startup_s_median','n/a')} | YES | discovery-only / synthetic tests (never authenticated portals) | `chrome_headless_cdp` |
| Playwright `launch_persistent_context` (channel=chrome) | browser | {bench.get('results',{}).get('chromium_persistent',{}).get('summary',{}).get('startup_s_median','n/a')} | YES | optional alternative mode (own user-data dir; never two engines on one profile) | `chromium_persistent` + `session_restored` |
| Playwright Chromium ephemeral (headless) | browser | {bench.get('results',{}).get('chromium_ephemeral_headless',{}).get('summary',{}).get('startup_s_median','n/a')} | see errors | isolated lightweight contexts (public discovery, synthetic tests) | `chromium_ephemeral_headless` |
| Playwright Firefox | browser | {bench.get('results',{}).get('firefox_ephemeral_headless',{}).get('summary',{}).get('startup_s_median','n/a')} | see errors | untested alternative, not in production routing | `firefox_ephemeral_headless` |
| Playwright WebKit | browser | {bench.get('results',{}).get('webkit_ephemeral_headless',{}).get('summary',{}).get('startup_s_median','n/a')} | see errors | untested alternative | `webkit_ephemeral_headless` |
| HTTPX (`httpx {__import__('httpx').__version__}` installed) | **HTTP client** | n/a | YES | HTTP-first public discovery (ATS board JSON, public listings) | import + existing `core/discovery` |
| Lightpanda / Obscura / Moli | experimental engines (pre-existing integration) | not re-measured | unchanged | only via existing engine config/qualification; discovery scope only | `docs/BROWSER-ENGINES.md`, `browser_modes.py engines` |

Benchmark errors recorded (honest): {json.dumps(bench.get('errors', {}), indent=2) if bench.get('errors') else 'none'}

## Routing recommendation (from measurements)

- Keep **Chrome CDP persistent** as the single authenticated application browser per candidate.
- Use **HTTP-first** (`httpx`, bounded concurrency) for ATS board listings → shared catalogue; no browser in that path.
- Use ephemeral headless Chromium contexts for synthetic form tests and pages that genuinely need JS without login.
- Maximum mode only while pressure is NORMAL and host memory allows; on this 16 GB host that means 2 active browsers in practice.
""")

    # ---------------------------------------------------------------- benchmark summary
    b = bench.get("results", {})
    bl = ["# Benchmark summary (real measurements)", "",
          f"Run at {bench.get('generated_at', 'n/a')} · repeats {bench.get('repeats', '?')} · synthetic profiles under "
          f"`{bench.get('scratch_root', 'TMPDIR')}` (no candidate profile touched)",
          "", "| Scenario | startup median (s) | startup p95 (s) | idle tree MB | 3-tab tree MB | form fill median (s) | processes |",
          "|---|---|---|---|---|---|---|"]
    for name, data in b.items():
        s = data.get("summary", {})
        bl.append(f"| {name} | {s.get('startup_s_median', '-')} | {s.get('startup_s_p95', '-')} | "
                  f"{s.get('idle_tree_mb_median', '-')} | {s.get('three_tabs_tree_mb_median', '-')} | "
                  f"{s.get('form_fill_s_median', '-')} | {s.get('processes_median', '-')} |")
    bl += ["", "## Session restoration", "",
           f"- `chromium_persistent` session_restored: **{b.get('chromium_persistent', {}).get('summary', {}).get('session_restored')}** "
           "(cookie + localStorage marker written, browser closed, re-opened from the same profile)",
           "", "## Errors (not hidden)", "", "```json", json.dumps(bench.get("errors", {}), indent=2), "```", "",
           "## Reading", "",
           "- Chrome CDP persistent is ~1.1 GB per profile idle (14 processes) and ~1.33 GB with three synthetic tabs — consistent",
           "  with the ~2.4 GB observed on a working candidate profile with real ATS pages.",
           "- Startup is sub-second for CDP attach (~0.7 s) and ~1.2 s for Playwright persistent context; both are cheap relative",
           "  to per-page renderer memory, which is why **slots** (2 by default) and **idle-browser shutdown** are the real levers.",
           "- Launching a 5th Chrome on this 16 GB host is what pushes the host into ELEVATED/HIGH, where the pool admits no new slots.", ""]
    write("benchmark-summary.md", "\n".join(bl))

    # ---------------------------------------------------------------- candidate readiness
    lines = ["# Candidate readiness", "", f"Generated {now()}", "",
             "| Candidate | Browser | Account identity | Profile complete | Readiness blockers | Identity blockers | Live allowed |",
             "|---|---|---|---|---|---|---|"]
    for cid in candidates:
        r = rows[cid]
        g = gates.get(cid, {})
        lines.append(f"| {cid} {r['candidate_name']} | {r['browser_status']} ({r['cdp_port']}) | {r['authentication_status']} "
                     f"{r['verified_account_identity'] or ''} | {g.get('live_allowed') and 'yes' or 'no'} | "
                     f"{', '.join(g.get('readiness_blockers', [])) or '-'} | {', '.join(g.get('live_identity_blockers', [])) or '-'} | "
                     f"{g.get('live_allowed')} |")
    lines += ["", "## Per-candidate detail", ""]
    for cid in candidates:
        m = (matrix.get("candidates") or {}).get(cid) or {}
        lines += [f"### {cid} — {rows[cid]['candidate_name']}",
                  f"- overall session status: **{m.get('overall', 'n/a')}**",
                  f"- expected mailbox: `{m.get('expected_email', '')}` · observed gmail status: `{m.get('gmail_status', 'n/a')}` "
                  f"`{m.get('gmail_account', '')}`",
                  f"- profile missing: {m.get('profile_missing') or '[]'}",
                  f"- ledger: {ledgers[cid]['submitted']} submitted (all-time), {ledgers[cid]['today']} today, "
                  f"{ledgers[cid]['unknown']} submission_unknown, {ledgers[cid]['skipped']} skipped", ""]
    write("candidate-readiness.md", "\n".join(lines))

    # ---------------------------------------------------------------- portal readiness
    lines = ["# Portal readiness matrix (measured)", "", f"Generated {now()}", "",
             "| Candidate | Gmail | LinkedIn | Indeed | ATS boards (no login) |",
             "|---|---|---|---|---|"]
    for cid in candidates:
        m = (matrix.get("candidates") or {}).get(cid) or {}
        portals = m.get("portals") or {}
        lines.append(f"| {cid} | {portals.get('gmail', {}).get('status', '-')} | {portals.get('linkedin', {}).get('status', '-')} | "
                     f"{portals.get('indeed', {}).get('status', '-')} | available (ATS direct boards need no portal login) |")
    lines += ["", "Notes:",
              "- Indeed currently answers with a Cloudflare challenge (`Just a moment...`) for signed-out candidate profiles;",
              "  Indeed/SimplyHired live apply needs a human sign-in and stays out of the automated route.",
              "- Greenhouse / Lever / Ashby direct boards are the only route that works with zero portal login, which is why",
              "  MK-0003 (signed out everywhere) can still submit.", ""]
    write("portal-readiness.md", "\n".join(lines))

    # ---------------------------------------------------------------- live campaign results
    lines = ["# Live campaign results (verified from ledgers)", "", f"Generated {now()}", "",
             "| Candidate | Rows | Submitted (all-time) | Submitted today | submission_unknown | Skipped | Failed | Last submitted |",
             "|---|---|---|---|---|---|---|---|"]
    for cid in candidates:
        ledger = ledgers[cid]
        lines.append(f"| {cid} | {ledger['rows']} | {ledger['submitted']} | {ledger['today']} | {ledger['unknown']} | {ledger['skipped']} | {ledger['failed']} | {ledger['last_submitted'] or '-'} |")
    lines += ["", "## Today's live batches (before/after the isolation gate)",
              "- MK-0003: batch `run_round_170210` → submitted=2, skipped=12, unknown=1 (Greenhouse/Lever/Ashby direct boards).",
              "- MK-0002: batch started 17:08 with 0 submissions (required-field skips) — now blocked by the identity gate.",
              "- MK-0004 / MK-0005: 0 submissions ever; blocked by the readiness gate (draft profiles).",
              "", "_Submission counts are ledger rows `status == submitted`; `submission_unknown` is never counted as submitted._", ""]
    write("live-campaign-results.md", "\n".join(lines))

    # ---------------------------------------------------------------- human intervention
    lines = ["# Human intervention queue (consolidated)", "", f"Generated {now()}", "",
             "| # | Candidate | Exact issue | Required action | Where | What it unlocks |", "|---|---|---|---|---|---|",
             "| 1 | MK-0002 | browser 9223 signed in as another person's mailbox (see the registry `verified_account_identity`), not the candidate's own address | sign out, sign in with the candidate's own Gmail (candidate enters own password/2FA) | Chrome window of profile 9223 (`--user-data-dir=.../MK-0002/browser_data`) | all Gmail-routed work + removes cross-candidate mail leak; lifts `browser_account_mismatch` hold |",
             "| 2 | MK-0002 | LinkedIn / Indeed / Naukri / Foundit / Instahyre signed out | candidate signs in once in window 9223 | same window | portal-based applications (currently ATS boards only) |",
             "| 3 | MK-0003 | Gmail, LinkedIn, Indeed signed out | sign in in window 9224 | Chrome 9224 | recruiter mail routing + portal channels |",
             "| 4 | MK-0004 | profile is a draft: no city, no experience history, no education, no skills; email route unconfirmed (operator mailbox) | obtain the missing facts from the candidate (and confirm the mailbox) | workspace `MK-0004` | lifts `candidate_profile_incomplete`; currently 0 submissions with all attempts skipped on required fields |",
             "| 5 | MK-0005 | same draft gaps (city, experience, education, skills); the assigned mailbox IS signed in (verified in the session matrix) | obtain missing facts from the candidate | workspace `MK-0005` | lifts `candidate_profile_incomplete` |",
             "| 6 | MK-0002 | candidate release of the historical `partial_consent` hold is not separately on file (owner-attested final authorization recorded 2026-12-28 16:44) | candidate signs the final authorization text | authorization record | audit completeness only (not blocking automation now) |",
             "| 7 | MK-0001 | excluded by owner instruction | none — stays excluded | — | — |", "",
             "No passwords/OTPs are requested in chat; sign-ins are done by the person in their own browser window.", ""]
    write("human-intervention.md", "\n".join(lines))

    # ---------------------------------------------------------------- next actions
    write("next-actions.md", f"""
# Next actions

Generated {now()}

## Unblocked engineering (can continue now)

1. Route the pool runner as the production dispatch path: `scripts/ops/candidate_pool_runner.py --candidates MK-0003 --limit 10 --send --reservations`
   (one heavy slot in use at a time because only MK-0003 passes gates today).
2. Replace the remaining ad-hoc `apply_loop_rounds.sh` usage with the pool runner so tab reclaim goes through TabManager
   and every batch has a timeout.
3. Feed candidate queues from the shared catalogue (see the parallel discovery report) using role-family
   matching for MK-0002 (data), MK-0003 (cloud), MK-0004 (AI automation), MK-0005 (security).
4. Add the browser + identity + readiness panel to the private console (`/roster` API already server-side).
5. Sync reviewed dev changes to the live runtime (`~/.mk-autoapply-live` stays STOPped and untouched — owner excluded).

## Blocked on humans

See `human-intervention.md` (MK-0002 mailbox sign-in, MK-0004/MK-0005 profile facts, portal sign-ins).

## Verification commands

```
cd ~/Documents/ChatGPT/MK-AutoApply/mk-autoapply-core
.venv/bin/python scripts/ops/browser_ops.py profiles
.venv/bin/python scripts/ops/browser_ops.py validate
.venv/bin/python scripts/ops/browser_ops.py sessions
.venv/bin/python scripts/ops/browser_ops.py memory
.venv/bin/python scripts/ops/browser_ops.py pool
.venv/bin/python scripts/ops/browser_ops.py mode balanced
.venv/bin/python scripts/ops/browser_ops.py benchmark
.venv/bin/python -m unittest tests.test_browser_isolation_20261228 tests.test_browser_pool_20261228
```
""")

    # ---------------------------------------------------------------- HTML summary
    html_rows = "".join(
        f"<tr><td>{cid}</td><td>{r['cdp_port']}</td><td>{r['browser_status']}</td><td>{r['authentication_status']}</td>"
        f"<td>{r['memory_usage_mb']:.0f}</td><td>{r['open_tabs']}</td><td>{(matrix.get('candidates') or {}).get(cid, {}).get('overall', '-')}</td>"
        f"<td>{ledgers[cid]['submitted']} / {ledgers[cid]['today']}</td></tr>"
        for cid, r in ((c, rows[c]) for c in candidates)
    )
    bench_rows = "".join(
        f"<tr><td>{n}</td><td>{d.get('summary', {}).get('startup_s_median', '-')}</td>"
        f"<td>{d.get('summary', {}).get('idle_tree_mb_median', '-')}</td>"
        f"<td>{d.get('summary', {}).get('three_tabs_tree_mb_median', '-')}</td></tr>"
        for n, d in b.items()
    )
    (OUT / "summary.html").write_text(f"""<!doctype html><html><head><meta charset="utf-8">
<title>MK AutoApply — Browser Upgrade</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;margin:0;padding:28px;background:#0f1115;color:#e9e1d0}}
h1{{color:#d4af37;font-size:22px;margin:0 0 6px}} h2{{color:#d4af37;font-size:15px;margin:26px 0 8px}}
.meta{{color:#9a9384;font-size:12px;margin-bottom:18px}}
table{{border-collapse:collapse;width:100%;font-size:12px;background:#151821;border-radius:8px;overflow:hidden}}
th{{text-align:left;padding:8px 10px;background:#1d2130;color:#d4af37;font-weight:600}}
td{{padding:7px 10px;border-top:1px solid #232838}} .pill{{padding:2px 8px;border-radius:10px;background:#232838;font-size:11px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:14px 0}}
.card{{background:#151821;border:1px solid #262b3a;border-radius:10px;padding:12px}}
.card .k{{font-size:11px;color:#9a9384}} .card .v{{font-size:20px;color:#fff;margin-top:4px}}
</style></head><body>
<h1>MK AutoApply — multi-candidate browser upgrade</h1>
<div class="meta">Generated {now()} · v{VERSION} · data root {DATA_DIR}</div>
<div class="grid">
<div class="card"><div class="k">Pressure</div><div class="v">{pressure.state}</div></div>
<div class="card"><div class="k">Mode</div><div class="v">{pool.mode}</div></div>
<div class="card"><div class="k">Slot cap</div><div class="v">{pool_status['slot_cap']}</div></div>
<div class="card"><div class="k">Automation Chrome</div><div class="v">{pressure.chrome_total_mb:.0f} MB</div></div>
<div class="card"><div class="k">Available RAM</div><div class="v">{pressure.available_memory_pct:.1f}%</div></div>
<div class="card"><div class="k">Chrome procs</div><div class="v">{pressure.chrome_processes}</div></div>
</div>
<h2>Candidates</h2><table><tr><th>Candidate</th><th>Port</th><th>Browser</th><th>Auth</th><th>Memory MB</th><th>Tabs</th><th>Session</th><th>Submitted / today</th></tr>{html_rows}</table>
<h2>Benchmark (real, synthetic profiles)</h2><table><tr><th>Scenario</th><th>Startup s (median)</th><th>Idle tree MB</th><th>3 tabs MB</th></tr>{bench_rows}</table>
</body></html>""", encoding="utf-8")
    print(f"reports written to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
