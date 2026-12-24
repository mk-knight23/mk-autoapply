# Future Browser Retirement Options (V1 roadmap notes)

Current state: Google Chrome remains the only engine qualified for application work; discovery and
rendering have qualified Chrome-free alternatives (lightpanda, obscura, moli, webkit,
playwright_chromium — all discovery-only). Nothing here is required today; it documents the paths
that exist if Chrome should later be dropped.

## What blocks retirement today

| Blocker | Why | Unblock path |
|---|---|---|
| Authenticated candidate sessions live in the Chrome profile (`~/.mk-autoapply-live/user_data`) | session storage is Chrome-specific; importing cookies into other engines is against policy | re-authenticate inside Playwright persistent profiles per candidate (manual, per portal) |
| Portal drivers are Chrome/CDP-only (`get_context`, verified drivers) | they use Playwright over CDP 9222 | point `get_context` at a Playwright-managed persistent context engine (`PlaywrightBrowserEngine(persistent=True)`) per platform, then qualify one portal at a time |
| No form/upload/submission qualification outside Chrome | policy: submission authority needs evidence + isolation verification | qualify a full engine (webkit or playwright_chromium) on synthetic forms first, then one low-risk ATS |
| Anti-bot/Cloudflare behaviour | Chrome currently passes more checks | out of scope — switching engines to evade a site restriction is explicitly forbidden |

## Retirement ladder (each step independently revertible)

1. **Discovery**: already Chrome-free by default (API/HTTPX/static → lightweight). Set
   `browser_modes.py mode no_google_chrome` to prove the path; live cron stays paused until approved.
2. **Rendering/inspection**: WebKit or Playwright Chromium via `PlaywrightBrowserEngine`; promote to
   `inspection_only` then `form_preparation` after fixture + synthetic-form evidence.
3. **Portal drivers**: run one driver against a Playwright persistent Chromium/WebKit context behind
   the same TabManager admission interface; compare completed workload parity before switching.
4. **Submissions**: only after a qualified engine passes an approved synthetic end-to-end submission
   with evidence ledger comparison. Until then, `chromium_free` returns `NO_COMPATIBLE_ENGINE` for
   submission by design.
5. **Uninstall**: never automatic. Chrome stays installed; the operating modes can disable it without
   removing it (`browser_modes.py allow-chrome off`, `mode no_google_chrome` / `chromium_free`).

## Rollback

`browser_modes.py restore` (or `mode auto` + `allow-chrome on`) restores Chrome routing instantly.
