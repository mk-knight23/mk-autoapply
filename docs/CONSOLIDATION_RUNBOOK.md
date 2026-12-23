# MK AutoApply & MK Gmail Handler — Consolidation Runbook

## 1. Repository Disposition Table

| Folder | Upstream | Branch | Role & Disposition |
|---|---|---|---|
| `mk-autoapply-core/` | `mk-knight23/mk-autoapply` | `codex/consolidate-core` (from `codex/discovery-preview` `d790509`) | **Primary Application Owner (`v1.0.39`).** Sole runner, `company_guard.py`, `lifecycle.py`, `applications.csv`. |
| `mk-handler-pilot/` | `mk-knight23/mk-gmail-handler` | `codex/consolidate-handler` (from `codex/evidence-export` `a0ea430`) | **Primary Email Owner (`v1.0.0`).** Sole Gmail reader, classifier, reply policy, `evidence.v1` exporter, `hr_review`. |
| `mk-autoapply-v4/` | `mk-knight23/mk-autoapply-v4` | `main` (`4668908`) | **Donor → Archive.** Ported `trapDetector`, per-skill experience guard, posting-date & duplicate rules. |
| `autojob/` | `mk-knight23/autojob` | `main` (`b9fa177`) | **Read-Only Discovery Donor.** Staging queue (`autojob_stage.py`); competing bots/scheduler/DB kept disabled. |
| `hr-outreach-system-v2/` | `mk-knight23/hr-outreach-system-v2` | `main` (`ee3a01b`) | **Suppression Reference Only.** Read-only `contacts`+`email_logs` input to `hr_review.py`; no sending. |
| `dubai-command-center/` | `mk-knight23/dubai-command-center` | `main` (`ad10b13`) | **UX Reference Only.** Personal travel/finance/CRM kept separate. |
| `global-remote-work-intelligence/` | `mk-knight23/global-remote-work-intelligence` | `main` (`05554b2`) | **Research Export Only.** Consumed offline via `remote_research.py --remote` (`conflicts.json` v1 + CSVs). |

## 2. Runtime Drift Summary (`mk-autoapply-core` vs `~/.mk-autoapply-live`)

Compared 151 Python/extension/config files on 2026-12-23:
- **133 identical** code/config files.
- **11 core-only** files: `core/common/public_listing.py` + 10 `scripts/tools/*` preview/dashboard/evidence/autojob/remote modules.
- **1 live-only** file (`core/common/campaign_fit.py`) + **6 differing** files (`discovery_store.py`, `ats/ashby.py`, `mygreenhouse/driver.py`, `wellfound/driver.py`, `ziprecruiter/driver.py`, `scripts/run.py`).
- **Dispositions:**
  - `ats/ashby.py` `_select_known_city` → **Ported with test** into `codex/consolidate-core`.
  - `campaign_fit.py` role/seniority/experience/sponsorship/geography checks → **Ported cleanly** into `core/common/eligibility.py:evaluate_posting_eligibility` without hardcoded personal cities.
  - `scripts/run.py` `account-holds.json` gate → **Ported** into `CandidateContext.load_account_holds` + `scripts/run.py`.
  - `discovery_store.py` & `wellfound/driver.py` in live → **Superseded** by `codex/discovery-preview` (`75afdb0`, `d790509`).
  - Private `config.yaml`, `profile.json`, `answers.json`, `applications.csv`, `campaign*.yaml` → **Private configuration** (never committed).

## 3. Ownership & Narrow Contract Schemas

- **`applications.csv` (Owner: AutoApply):** Append-only ledger (`timestamp,platform,job_id,title,company,url,status,reason,application_id`). Derived indexes (`registry.sqlite`, `queue_state.json`, Handler `applications` table) are rebuildable from `applications.csv`.
- **AutoApply → Handler (`projection.json` + `scope.json` via `scripts/tools/evidence_scope.py`):** 7-field projection + 32-hex `candidate` and `row_hash` list. Read-only for Handler.
- **Handler → AutoApply (`evidence.v1` via `gmail_handler.evidence_export`):** `schema: "evidence.v1"`, `events: [{candidate, event_id, row_hash, kind, occurred_at, confidence}]`. Reconciled idempotently by `scripts/tools/evidence_preview.py`; legacy `applied` maps to `legacy_applied_unconfirmed` and unknowns never auto-promote to `submitted`.
- **Global Remote → Dashboard (`scripts/tools/remote_research.py`):** Reads `platforms.csv`, `claims.csv`, `pricing.csv`, plus `conflicts.json` (`schema_version: 1`) / `claim-conflicts.json` (`version: 1`) and `freshness.json`.

## 4. Candidate Configuration Example (Redacted)

```json
{
  "candidateId": "MK-0002",
  "fullName": "Synthetic Candidate",
  "country": "India",
  "city": "Pune",
  "yearsOfExperience": "3",
  "requiresSponsorship": true,
  "authorizedCountries": ["India"],
  "target_roles": ["AI Engineer", "Applied AI Engineer", "AI Solutions Engineer"],
  "target_markets": ["us", "uk", "uae", "singapore", "remote"],
  "allowed_platforms": ["wellfound", "indeed", "ziprecruiter", "simplyhired", "ats", "mygreenhouse"]
}
```

## 5. Nine-Ecosystem Scope & Capability Matrix

| Ecosystem | Discovery | Employer Resolution | Assisted/Form Fill | Final Submit & Receipt | Campaign Status |
|---|---|---|---|---|---|
| Wellfound | Implemented | N/A (native) | Implemented | Implemented (`application_id`) | Enabled |
| Indeed | Implemented | Implemented (`overflow`) | Assisted (`--assisted`) | Handoff only (`awaiting_submit`) | Enabled (assisted) |
| ZipRecruiter | Implemented | Implemented | Implemented | Implemented (screenshot receipt) | Enabled |
| SimplyHired | Implemented | Handoff to Indeed/ATS | Via `portal_batch.py` | Via `portal_batch.py` | Enabled |
| HiringCafe | Implemented (MCP) | Queue output | Manual/ATS | Manual/ATS | Discovery-only |
| Google Jobs | Manual/Disabled | — | — | — | Disabled w/o auth |
| Greenhouse / MyGreenhouse | Implemented | Implemented | Implemented | Implemented (receipt + email) | Enabled |
| Lever | Implemented | Implemented | Implemented | Implemented (receipt + email) | Enabled |
| Ashby | Implemented | Implemented | Implemented (`_select_known_city`) | Implemented (receipt + email) | Enabled |
| NaukriGulf / LinkedIn / Dice / BuiltIn / Glassdoor | Preserved | Preserved | Preserved | Preserved | **Disabled for campaign** |

## 6. Clean Setup, Verification & Integrated Simulation Commands

```bash
# AutoApply safe fixture verification + integrated cross-product simulation (no live workers/network)
cd mk-autoapply-core
.venv/bin/python scripts/tools/verify_consolidation.py
.venv/bin/ruff check core scripts tests --select F401,F841,E401,E702,E741
.venv/bin/mypy core scripts --ignore-missing-imports --explicit-package-bases
.venv/bin/pip-audit -r requirements.txt

# Handler safe fixture verification + security check (isolated tmp_path; preserves STOP)
cd ../mk-handler-pilot
.venv/bin/python scripts/ops/verify_fixtures.py
```

## 7. Migration, Rollback & Redacted Release Checklist

- **Rollback:** Both consolidation branches (`codex/consolidate-core` from `d790509`, `codex/consolidate-handler` from `a0ea430`) keep `main` and prior pilot tips intact. Roll back via `git checkout codex/discovery-preview` / `git checkout codex/evidence-export` without touching runtime `applications.csv` or `recruitment.db`.
- **Pre-release gates (all must pass before unpausing):**
  1. `STOP` / `PAUSE` markers verified; both systems paused until owner review.
  2. `pip-audit` clean (`pypdf>=7.4.2`) and `scripts/security_check.sh` passes.
  3. Clean `web/` build executed with Node 22 LTS (do not ship stale `web/dist`).
  4. Runtime parity confirmed against staging tree built from tested commits.
  5. Owner remediates historical tracked PII in `mk-handler-pilot` (`scripts/ops/*_batch.py`, `knowledge/`), rotates any exposed dashboard/OAuth tokens, and audits GitHub Pages `/docs`.
