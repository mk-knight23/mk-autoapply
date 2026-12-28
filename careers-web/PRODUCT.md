# Product

<!-- impeccable:product-schema 1 -->

## Product
Careers by Musharraf — a personal career-assistance service (free pilot for 10 candidates) that helps job seekers with profile review, job discovery, application management, recruiter communication support, interview preparation and offer/joining support. The public website is `careers-web/` in `mk-autoapply-core`; it registers candidates and hands them to the private operator console.

## Platform
web

## Stack
React 19 + Vite 8 (no UI framework, custom CSS tokens), Python 3.12 stdlib intake service (`scripts/careers/intake_server.py`), SQLite + private file storage, existing candidate workspace CLI (`scripts/ops/candidates.py import-intake`). Deploy target: Vercel static SPA for `careers-web` + a server-side intake endpoint; the operator console and automation stay local.

## Users
- **Candidates** — job seekers, fresh graduates, experienced professionals, technology/AI engineers, career switchers, remote and international job seekers. Non-technical; they must understand the service without knowing anything about automation internals.
- **Operator (Musharraf)** — reviews registrations, approves authorisation, runs campaigns, tracks applications, replies, interviews, offers and joining.

## Product Purpose
Turn interest into a reviewed registration in about two minutes, then hand the candidate to the operator with all data in one private place. The public site must communicate *employment support* honestly (no placement rates, no invented outcomes, no technical jargon).

## Positioning
Warm, premium, personal — "a helping hand for your next career move". One named person, ten free pilot places, explicit consent, no passwords ever requested. Distinct from generic blue-purple SaaS job tools and from luxury/crypto gold aesthetics.

## Operating Context
- Registration does **not** authorise applications; authorisation is a separate operator step (`authorization.json: pending` on import).
- Never collect email/portal passwords, cookies or OTPs.
- The live campaign is STOPped; nothing in this website launches or submits anything.
- Résumé files are private (0600, private directory); the public build carries no candidate data.

## Capabilities and Constraints
- Routes: `/`, `/how-it-works`, `/services`, `/about`, `/apply`, `/faq`, `/privacy`, `/terms`, `/contact`, `/registration-success` (plus clearly-labelled `/candidate-preview` and `/admin-preview` sample-data previews).
- `/apply`: 4-step accessible form (Personal → Career → Profile/résumé → Review & consent), inline validation, error summary, upload progress, duplicate handling, network-failure recovery, opaque reference on success.
- Intake service: validation + type/size/magic checks, SQLite store with dedupe (submission id + email), private résumé files, rate limit, token-gated operator inbox (list / status / import).
- Import CLI: `candidates.py import-intake <ref|json>` — idempotent, pending authorisation, disabled schedule, no browser launch, no submission.
- No candidate login in this milestone; candidate dashboard is a labelled preview.

## Brand Commitments
- Business name: **Careers by Musharraf** (configurable). Founder: Musharraf Kazi — AI engineer, full-stack engineer, independent consultant; software engineering experience including enterprise delivery at Wipro; international freelance projects; AI automation work.
- Bright "Golden Glass" identity: warm ivory / pearl / champagne with signature gold `#D4AF37`; restrained frosted glass only on nav, hero journey panel, pilot invitation; solid surfaces for forms and tables.
- Copy is plain, specific and human. No "unlock your potential" style lines, no fake testimonials/logos/counters.

## Evidence on Hand
- Screenshots in `~/Downloads/MK-Hermes/Golden-Careers-Showcase/screenshots/` (desktop, mobile, states) captured with Playwright.
- QA results JSON, lab performance numbers, contrast calculations, unit tests for the intake service and import CLI, E2E registration run against the local stack.
- No approved founder photograph; founder section uses a typographic seal placeholder. No real candidate outcomes are shown anywhere.

## Product Principles
1. The candidate decides: registration ≠ application authorisation.
2. Say less, mean it: honest service facts instead of invented metrics.
3. One primary action per screen; the next step is always obvious.
4. Forms are solid, legible and recoverable — glass never touches data entry.
5. Accessible by default: labels, error summary, focus rings, 44px targets, reduced motion.

## Accessibility & Inclusion
Target WCAG 2.2 AA. Semantic landmarks, skip link, visible focus ring (`0 0 0 2px ivory, 0 0 0 4px #896519`), `aria-invalid` + `aria-describedby` on fields, error summary with links and focus move, status regions (`role=status`) for upload/submit, keyboard-operable nav and mobile menu (Escape closes), `prefers-reduced-motion` respected, tables with captions/headers, charts paired with value tables, colour never the only status cue (dot + label).
