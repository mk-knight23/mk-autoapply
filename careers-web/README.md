# Careers by Musharraf — public website (`careers-web/`)

The customer-facing website for the career-assistance service: 10 public routes, an accessible
4-step registration form, and a preview candidate dashboard / operator console. It talks to the
local intake service (`scripts/careers/intake_server.py`) in this repo.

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

## Routes
`/` · `/how-it-works` · `/services` · `/about` · `/apply` · `/faq` · `/privacy` · `/terms` · `/contact`
· `/registration-success` — plus two clearly labelled sample-data previews: `/candidate-preview`, `/admin-preview`.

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

## Deployment (prepared, not executed)
`vercel.json` sets SPA rewrites + security headers for a static Vercel deploy of `dist/`. The intake
API must run as a server-side endpoint with `CAREERS_ADMIN_TOKEN` and `CAREERS_DATA_DIR` set in the
host environment (never in the browser bundle). Do **not** deploy the operator console or the local
automation; DNS (`careers.mkazi.live`) is not changed by this repo.
