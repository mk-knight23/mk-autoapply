# Careers by Musharraf — public website (`careers-web/`)

Careers by Musharraf offers a four-step registration form, a private receipt page and a
protected operator inbox. The deployed site uses the Node APIs in this folder. The optional
local Python intake service only supports the older registration workflow.

## Run locally

```bash
# 1) intake API (private store, token-gated operator inbox)
cd mk-autoapply-core
CAREERS_ADMIN_TOKEN=careers-demo-ops \
CAREERS_INTAKE_DIR=$HOME/.mk-careers-intake \
CAREERS_DATA_DIR=$HOME/mk-autoapply-data \
CAREERS_ALLOWED_ORIGINS=http://127.0.0.1:8800 \
.venv/bin/python scripts/careers/intake_server.py --port 8795

# 2) website (dev, proxies /api → 8795)
cd careers-web && npm install && npm run dev        # http://127.0.0.1:8800

# production build / preview
npm run build && npx vite preview --host 127.0.0.1 --port 8801
```

Operator inbox: `http://127.0.0.1:8795/intake-admin?token=<CAREERS_ADMIN_TOKEN>`
Import a registration into a candidate workspace (authorization stays **pending**, schedule stays off):

```bash
CAREERS_INTAKE_DIR=$HOME/.mk-careers-intake \
  .venv/bin/python scripts/ops/candidates.py --data-dir $HOME/mk-autoapply-data import-intake MK-C-XXXXXX
```


## Production backend

The site is deployed at https://mk-careers.vercel.app as a static SPA **plus Vercel Functions**
in `api/` (`intake/` and `operator.js`), backed by the private Vercel Blob store
`mk-careers-intake`. Full operational notes: `../docs/CAREERS-PRODUCTION.md`.

- `GET /api/intake/health` → storage/email readiness; `POST /api/intake` → registration;
  `POST /api/intake {action:"upload-url"}` → presigned PUT for résumés > 2.5 MB (up to 5 MB).
- Operator inbox: **https://mk-careers.vercel.app/ops** — sign in with the operator token
  (kept in `~/.mk-careers/operator-token.txt`, 0600; also `CAREERS_OPERATOR_TOKEN` in Vercel).
  Session is an HttpOnly cookie; the token is never put in a URL.
- Local run against the real backend: `vercel dev --listen 8820` (uses `.env.local`), then
  `CAREERS_API_ORIGIN=http://127.0.0.1:8820 npx vite --bypass-lock`.
- Tests: `npm test` (API handlers, in-memory store) · `npm run build`.
- Env vars (Vercel, all environments): `BLOB_READ_WRITE_TOKEN` (auto), `CAREERS_OPERATOR_TOKEN`,
  `CAREERS_SUPPORT_EMAIL`; optional `RESEND_API_KEY` + `EMAIL_FROM` for confirmation email.

## Routes
`/` · `/how-it-works` · `/services` · `/about` · `/apply` · `/faq` · `/privacy` · `/terms` · `/contact`
· `/registration-success` · `/dashboard` · `/ops`

- `/candidate-preview` and `/admin-preview` remain compatible aliases for the protected views.
- `/contact` posts a private enquiry with `action=contact` to the intake API. Operators read
  these messages in the Contact inbox on `/ops`. This workflow sends no email and creates
  no candidate registration.
- `GET /api/intake?action=status` uses a secure HttpOnly receipt cookie from a successful
  registration, valid for seven days on the same device. A reference alone cannot grant access.
  Only recorded outcome totals are included. No local candidate database is published.
- Run `npm run build` then `../.venv/bin/python qa/launch_smoke.py` from this directory
  for an isolated Chromium test with an ephemeral loopback server and in-memory store.

## QA

```bash
PLAYWRIGHT_BROWSERS_PATH=$HOME/.mk-autoapply-eval/browsers \
  .venv/bin/python careers-web/qa/visual_qa.py --site http://127.0.0.1:8800 --out ~/Downloads/MK-Hermes/Golden-Careers-Showcase
.venv/bin/python careers-web/qa/contrast_and_perf.py --perf     # needs the 8801 preview running
```

## Docs
`PRODUCT.md` (product truth), `DESIGN.md` (design system), `design-system/MASTER.md` (curated tokens
+ how the UI UX Pro Max output was reconciled with the brief), `design-system/design-system/mk-careers/`
(generated system + page overrides).

## Deployment

`vercel.json` sets SPA rewrites + security headers. Project `mk-careers`
(team `mkknights-projects`), root directory `careers-web`, production branch `main`
(any push to `main` deploys to production — use a branch + preview for changes).
Check public DNS and TLS for careers.mkazi.live before sharing the branded link.
