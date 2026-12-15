# Profile-first: complete the platform profile before applying

Every account-based platform (ZipRecruiter, Wellfound, Indeed, MyGreenhouse, LinkedIn,
Dice, BuiltIn — and Glassdoor/SimplyHired, which hand off to Indeed) now gets a
**profile gate**: the engine verifies that your candidate profile on that platform is
complete, and populates anything missing from `profile.json` + `answers.json`, **before**
any application runs on that platform. Applying without a verified profile is refused
unless you explicitly bypass the gate with `--skip-profile-check`.

## How it works

```
profile.json + answers.json
        │  build_payload()            core/profile/payload.py
        ▼
canonical profile payload  (name, headline, bio, location, links, skills, resume, …)
        │
        ▼
per-platform adapter             core/profile/adapters.py
   verify(page, payload)   →  ProfileStatus(ready | incomplete | needs_login | …)
   populate(page, payload, send=True)  → fills missing facts, clicks Save, re-verifies
        │
        ▼
gate                             core/profile/gate.py
   ensure_platform_profile(...)    records logs/profile_status.json
```

- **Only missing fields are filled.** Existing values saved on a platform are never
  overwritten.
- **Dry-run never saves.** Without `--send` the CLI verifies and reports what would be
  filled; the gate treats an unsaved fill as `incomplete`.
- **Status is recorded** in `logs/profile_status.json` (per-platform `status`, `missing`,
  `filled`, `notes`, `checked_at`).

## Adapters and what they check

| Platform | Profile URL | Verification | Populate |
|---|---|---|---|
| **Wellfound** | `wellfound.com/profile/edit` | name, bio, website, LinkedIn, GitHub, "what I've built", and the react-select values (location, primary role, years) | fills empty text fields with `safe_fill_text`; react-selects flagged for manual pick; clicks Save when present |
| **ZipRecruiter** | `/profile` + `/profile/edit/about-me` | about-me fields (first/last name, phone, headline, residence location), profile sections (about me, executive summary, work experience, education, skills), remote/relocate radios | fills empty about-me fields, clicks unanswered job-preference radios, clicks Save |
| **Indeed** | `profile.indeed.com` | signed-in session, resume present, name visible | uploads the resume file when missing (`--send`) |
| **MyGreenhouse** | `my.greenhouse.io/profile` | session, captcha check, profile sections | delegates to the existing 9-section `setup_profile` |
| **Glassdoor / SimplyHired** | — | aliases → Indeed profile | — |
| **Dice / LinkedIn / BuiltIn** | login-aware | session check; `needs_login` if signed out, `unsupported` if the profile page path is not verified | not automated yet (gate blocks them) |
| **ATS / HiringCafe** | — | `not_applicable` (no account profile) | — |

Live verification on 2026-12-15: **wellfound, ziprecruiter, indeed, mygreenhouse = ready**;
dice/linkedin = needs_login (signed out in the browser profile); builtin = unsupported
(profile path needs confirming).

## Continuous upgrade — every run, not once

Profile-first is a standing loop, not a one-time setup:

1. `build_payload()` derives a **fingerprint** (sha1 of the canonical facts: name,
   headline, bio, links, location, skills, degree, resume facts).
2. Every gate pass stores the fingerprint in `logs/profile_status.json`.
3. On the next run, if the fingerprint differs (you updated `profile.json` or
   `answers.json`), the gate treats the platform as needing an **upgrade** even when it
   was already `ready`:
   - with `--send`: `populate()` runs again and pushes the new facts into any field that
     is still empty on the platform, saves, and re-verifies;
   - without `--send`: the status stays `ready` with a note that an upgrade is pending.
4. A previously verified profile is never overwritten — the upgrade only fills empty
   fields.

So the loop is: keep `profile.json` / `answers.json` current → the next `run.py --send`
(or `profile_setup.py --send`) upgrades the profile on every platform → only then does
the engine apply.

## CLI

```bash
# verify every platform profile (read-only, no writes)
.venv/bin/python scripts/ops/profile_setup.py --verify-only

# verify and populate/save missing facts on specific platforms
.venv/bin/python scripts/ops/profile_setup.py --platform ziprecruiter,wellfound,indeed,mygreenhouse --send

# machine-readable
.venv/bin/python scripts/ops/profile_setup.py --json
```

Exit code 0 when every selected platform is `ready`.

## The gate inside `run.py`

`scripts/run.py` runs the gate for every selected platform **before** dispatching any
application worker:

- `ready` → the platform runs as normal.
- `incomplete` → `populate()` is attempted (when `--send` is on) and re-verified; still
  incomplete → the platform is skipped with a clear `[profile-gate]` line.
- `needs_login` / `blocked` / `unsupported` → the platform is skipped and the reason is
  printed; sign in with `scripts/setup/setup_login.py --platform <name>`.
- `not_applicable` (direct ATS, HiringCafe) → no change.

Flags:

- `--profile-only` — run the profile verification/populate for the selected platforms and
  exit without applying (combine with `--send` to persist).
- `--skip-profile-check` — bypass the gate (not recommended; propagated to child
  processes of multi-platform runs).

Multi-platform runs (`--platform all` / comma list) gate each platform up front and spawn
only the platforms that passed.

## Adding a new platform adapter

1. Subclass `ProfileAdapter` in `core/profile/adapters.py` with `platform`, `url`,
   `verify(page, payload)` and `populate(page, payload, answers, send)`.
2. Use `ProfileStatus(platform, status, url=…, missing=[…], filled=[…], notes=[…], saved=…)`
   — statuses: `ready`, `incomplete`, `needs_login`, `blocked`, `unsupported`, `unverified`,
   `error`.
3. Register it in `_ADAPTERS` (and `PROFILE_PLATFORMS`), add the alias if the platform
   hands off to another.
4. Add a unit test with a fake adapter (see `tests/test_profile_gate.py`), then verify
   live with `scripts/ops/profile_setup.py --platform <name> --verify-only`.
