# Design System — MASTER (curated, authoritative)

> Reconciled from the UI UX Pro Max generated system
> (`design-system/design-system/mk-careers/MASTER.md` + `pages/{homepage,registration,candidate-dashboard,admin-dashboard,analytics}.md`)
> with the owner's explicit brief. **The brief wins** wherever the generated palette/style
> conflicted (the generator proposed a dark "premium black + gold" palette and a
> "Liquid Glass" Apple-style treatment; the brief asks for a **bright** golden-glass career
> services identity — dark mode rejected, palette replaced by the tokens below).

## Direction
**Golden Glass, bright** = Champagne Editorial (serif confidence, ivory paper, fine gold rules)
+ Golden Glass (frosted nav + hero/pilot panels only) + Pearl Executive (operational clarity in
dashboards and tables).

## Tokens (source of truth: `src/styles/tokens.css`)
| Role | Token | Value |
|---|---|---|
| Brand gold (rules/fills only) | `--gold` | `#D4AF37` |
| Text-safe gold (links, eyebrows, focus) | `--gold-ink` | `#896519` |
| Deep bronze (display italic) | `--bronze` | `#684A12` |
| Champagne / soft | `--champagne` / `--champagne-soft` | `#F4E7BE` / `#FBF3DA` |
| Page / card / bands | `--ivory` `--pearl` `--warm` | `#FFFCF5` `#FFFFFF` `#F8F6F0` |
| Text | `--ink` `--ink-2` `--ink-3` | `#20201E` `#65635E` `#857F72` |
| Lines | `--line` `--line-strong` | `#E9E1D0` `#D9CEB4` |
| Status | success/warn/error/info | `#167653` `#93620B` `#A33446` `#2E5A88` (+ `-bg` tints) |
| Glass | bg / strong / border / blur | `rgba(255,253,247,.62)` / `.86` / `rgba(212,175,55,.30)` / `18px` |
| Elevation | `--shadow-1` `--shadow-2` | two-layer warm shadow, ≤0.30 alpha |

Contrast measured in `~/Downloads/MK-Hermes/Golden-Careers-Showcase/accessibility-contrast.json`:
every text pair used for content passes WCAG 2.2 AA; brand gold as text is 2.05:1 → **never
used for text**; `--ink-3` (3.88:1) is decorative only.

## Typography
- Display: **Instrument Serif** 400 (+ italic) — self-hosted latin woff2, preloaded.
- UI: **Plus Jakarta Sans** variable 400–700 — self-hosted latin woff2, preloaded.
- Mono: system mono stack for registration references only.
- Scale: hero `clamp(2.6rem, 5vw+1rem, 4.6rem)` → h2 `clamp(1.9rem, 2.2vw+1.2rem, 2.6rem)` → h3 ~1.06rem → body 1rem/1.6 → small 0.875 → eyebrow 0.74 uppercase tracking .16em. Tabular numerals for all metrics.

## Glass rules
- Allowed: sticky header, hero journey panel, "job discovery" panel, pilot invitation panel.
- Forbidden: forms, tables, legal prose, dense dashboards.
- Opaque fallback via `@supports not (backdrop-filter)`.

## Component inventory (implemented)
Header/nav (+mobile toggle), skip link, buttons (gold/ink/ghost/quiet, sm, block), eyebrow,
stat strip, numbered list, timeline, feature list, FAQ `<details>`, glass panel, journey
checklist, founder seal, pilot band, prose (legal), multi-step form (steps + progress + fields +
select + pill radios + upload + error summary + review rows + consent), upload area,
success panel with reference, dashboard shell (sidebar + KPI tiles + action queue + bar chart +
accessible value table + funnel + tables + badges + preview ribbon), footer.

## Page systems
- `homepage.md`, `registration.md`, `candidate-dashboard.md`, `admin-dashboard.md`, `analytics.md`
  (generated under `design-system/design-system/mk-careers/pages/`) were reviewed and applied:
  - homepage → narrative sections, single primary CTA, alternating layouts (no card grid).
  - registration → progress indicator, inline validation + error summary, upload feedback, mobile first.
  - dashboards → dense but calm tables, sidebar sections, sidebar 240px, KPIs first.
  - analytics → funnel for conversion, horizontal bars for platform comparison, every chart paired with a
    values table, colour never the only status cue.
