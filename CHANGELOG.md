# Changelog

All notable changes to this project. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning follows
[SemVer](https://semver.org/).

## [2.0.0] — 2026-12-11

First open-source release. Renamed and restructured from the private V2 engine; no personal
data ships in the repository.

### Added

- **Discovery:** Indeed GraphQL client (`core/platforms/indeed/api.py`) returning structured
  jobs with real posting dates and employer URLs across six markets.
- **Discovery:** SimplyHired parser reading the server-rendered `__NEXT_DATA__` payload —
  no browser required — with an `indeed`/`ext` routing flag.
- **Discovery:** `scripts/scrape/scrape_ats_boards.py` for Greenhouse, Lever and Ashby public
  boards, with an expandable company slug list.
- **Showcase website** (`web/`): React + Vite dashboard with a "Today" session report,
  platform matrix, ledger browser and a live telemetry API.
- **`goto_with_retry`** helper with exponential backoff.
- **Overlay dismissal** matching consent buttons by label, not vendor ids.
- **Phone sanitiser** reducing any value to a single dialable number.
- **Answer-bank intent families** for authorisation, sponsorship, consent and standard fields.
- **Docs:** `docs/PLATFORM_STATUS.md` with per-platform failure histograms.

### Changed

- All hard-coded candidate values removed from source; everything reads `profile.json`.
- `VALID_STATUSES` accepts `blocked` and `awaiting_submit` (previously raised, silently
  dropping rows).
- Cover-letter templates are profile-driven with neutral defaults.
- Repository restructured into `core/`, `scripts/`, `web/`, `tests/`, `docs/`, `extension/`.

### Fixed

- ZipRecruiter conversion: question text normalisation, multi-candidate lookup and searchable
  select fallback.
- ATS deadlock when two supervisors run: the stale child held `.ats_run.lock` and every new
  attempt exited with zero work.
- 559 `Page.goto` failures caused by single-attempt navigation.
- Duplicate-suppression blind spot where terminal-failure reasons were not excluded.

### Known issues

- Lever, Ashby and Workable submit but cannot always be confirmed; such rows are recorded as
  ambiguous and excluded from retries.
- Wellfound enforces 275 active applications per account.
- Indeed submission is assisted-only by design.

## [1.x] — private

Internal iterations: ZipRecruiter, MyGreenhouse, Wellfound and direct-ATS drivers, the atomic
run lock, supervised runner and the append-only ledger. Not publicly released.
