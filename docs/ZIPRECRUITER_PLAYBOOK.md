# ZipRecruiter Playbook (`core/platforms/ziprecruiter/`)

Isolated split-pane `1-Click Apply` engine running inside the single persistent Chrome window (`127.0.0.1:9222`) with zero page-reload thrashing.

---

## Verified Behavior & Architecture

1. **Search URLs & Pagination (`build_search_url`)**:
   - `location="Remote"` automatically normalizes to `location="United States"` + `refine_by_location_type=remote` (ZipRecruiter returns `0` jobs for raw `"Remote"`).
   - Paginates via `/jobs-search?...` (page 1) and `/jobs-search/{N}?...` (page N >= 2).
2. **Split-Pane Mass Loop (`apply_from_search_pages`)**:
   - Scans `<article>` cards on each page; with `quick_apply_only: true`, filters strictly to cards displaying `1-click apply` / `Quick apply`.
   - Deduplicates by both `lk=`/`jid=` ID and normalized `title|company` SHA-1 key (`_job_dedupe_key`) against `applications.csv`.
   - Clicks `[data-testid="job-card-activation"]`, waits until `[data-testid="apply-now-button"]` clears `aria-busy="true"` / `aria-disabled="true"`, and checks `"Applied"` / offsite `<a ...>` redirects.
3. **Multi-Step Modal, Custom Dropdowns & Checkboxes**:
   - Dynamically waits up to `3.5s` for `[role="dialog"]` content (`Applying to`, `Submit`, `Continue`, or `Send a message`) to mount.
   - Fills standard inputs, `<select>`, radio `<fieldset>`, **custom `<button aria-label>` dropdowns** (`[role="listbox"] [role="option"]`), and **affirmation checkboxes** (`agree`, `certify`, `affirm`, `understand`, `consent`).
   - Automatically dismisses **"Be Seen First"** upsell modals (`[data-testid="bsf-main-entrypoint-skip"]` / `"Skip for Now"`) and exit prompts (`Save & Exit`) via `_close_any_modal`.
4. **Cloudflare Safety Gate**:
   - Calls `is_cloudflare_challenge(page)` before every search page and card selection; halts immediately on `"Just a moment"` / `"Verify you are human"`.
5. **Profile Status**:
   - `/profile` (`teachdeepseek@gmail.com`) is **8/8 Complete** with `resume.pdf`, Wipro experience, M.S. Bidve B.Tech CSE (`8.5/10`), Skills, Links, and Executive Summary.

---

## Commands

```bash
# Dry-run 5 Quick Apply AI roles
.venv/bin/python scripts/run.py --platform ziprecruiter --max 5

# Live batch (1-Click Apply only, target 100 submissions)
.venv/bin/python -u scripts/run.py --platform ziprecruiter --send --target-sent 100
```

Related docs: [docs/PLATFORM_BLUEPRINT_AND_UPGRADES.md](docs/PLATFORM_BLUEPRINT_AND_UPGRADES.md) | [docs/SETUP_AND_CONFIG.md](docs/SETUP_AND_CONFIG.md)
