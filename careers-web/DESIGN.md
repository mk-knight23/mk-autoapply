# Design System: Careers by Musharraf

## Overview
**Golden Glass, bright.** A warm editorial career-services identity: ivory paper, champagne light, a signature gold used as line and fill (never as body text), instrument-serif display type against Plus Jakarta Sans interface text, and *restrained* frosted glass reserved for navigation and three hero-level surfaces. Direction combines the editorial confidence of *Champagne Editorial* with the frosted treatment of *Golden Glass* and the operational clarity of *Pearl Executive*. Modes: Persuade (home, services, about, pilot), Operate (registration, dashboards), Read (FAQ, privacy, terms).

## Colors
### Primary
- Brand gold `#D4AF37` — rules, rules-in-fills, CTA gradient base, icon accents. **Not** text on light surfaces (2.0:1).
- Interactive / accessible gold `#896519` — eyebrow labels, links, focus ring, small gold text (5.4:1 on ivory).
- Deep bronze `#684A12` — italics accent in display type, emphasised numerals.
- Soft champagne `#F4E7BE`, champagne-soft `#FBF3DA` — chip/dot/selection fills.
### Neutral
- Warm ivory `#FFFCF5` (page), pearl `#FFFFFF` (cards/tables), warm `#F8F6F0` and `#F2EDE1` (bands, inset fills).
- Ink `#20201E` (primary text, 16.4:1 on ivory), ink-2 `#65635E` (secondary, 5.9:1), ink-3 `#857F72` (tertiary/decorative only).
- Borders: `#E9E1D0`, strong `#D9CEB4`.
### Semantic
- Success `#167653` on `#E7F4EE` · Warning `#93620B` on `#FBF1DC` · Error `#A33446` on `#FBEBEE` · Info `#2E5A88` on `#EAF1F9` · Disabled `#B9B2A3`.
### Glass surfaces
- `--glass-bg rgba(255,253,247,.62)`, strong `.86`, border `rgba(212,175,55,.30)`, highlight `rgba(255,255,255,.65)`, blur `18px` (range 12–24).
- Opaque fallback via `@supports not (backdrop-filter)`.
### Named rules
- Gold is **never** body text; smallest text-safe gold is `#896519`.
- Hero and pilot surfaces may be glass; **forms, tables, legal prose are always solid**.
- No second accent hue; status colours carry semantic meaning only.

## Typography
- Display: **Instrument Serif** (400; italic for emphasis) — headlines, KPI numerals, journey brand marks.
- Interface: **Plus Jakarta Sans** 400–700 — body, labels, tables, buttons.
- Mono (references only): system mono / IBM Plex Mono fallback stack.
### Hierarchy
| Role | Size | Notes |
|---|---|---|
| Hero h1 | `clamp(2.6rem, 5vw+1rem, 4.6rem)` | line-height 1.02, max 16ch, italic accent word |
| h2 | `clamp(1.9rem, 2.2vw+1.2rem, 2.6rem)` | serif, 1.12 |
| h3 | ~1.06rem | sans 600 |
| Body | 1rem / 1.6 | max 62–74ch |
| Eyebrow | 0.74rem, .16em tracking, uppercase | gold-ink, 26px gold rule |
| Numerals | tabular (`font-variant-numeric: tabular-nums`) | KPI, stat strip, tables |

## Layout
- Container `min(1180px, 100% − 2×gutter)`; gutter `clamp(16px, 4vw, 40px)`.
- Rhythm: bands `clamp(48px, 7vw, 96px)`; splits `0.9fr/1.1fr` with `clamp(24px, 5vw, 72px)` gap; alternating flip.
- Breakpoints: 1024 (stack splits, dashboards single column), 820 (mobile nav), 480 (tight tables). Verified 320–1920 with no horizontal overflow.
- Header 68px sticky, frosted; dashboards use 240px sidebar shell.

## Elevation & Depth
Two-layer warm shadows only (`--shadow-1`, `--shadow-2` at ≤0.30 alpha); 1px champagne inner highlight on glass; no heavy drop shadows, no glow. Depth signals hierarchy, never decoration.

## Shapes
Radii: 10 (inputs, small), 16 (panels, tables), 24 (glass panels), pill (buttons, chips, badges). Cards are avoided where a hairline list reads better; section variety comes from layout (split, numbered list, timeline, stat strip, glass panel), not repeated cards.

## Components
- **Buttons**: gold gradient + ink text (primary), ink fill (rare), ghost with `--line-strong` border, quiet text link. Min 44px height, 1px lift on hover, no motion under reduced-motion.
- **Stat strip**: 4 hairline-divided serif numerals with captions.
- **Numbered list** (`01…`), **timeline** (gold spine + ring nodes), **featurelist** (icon tile + text), **FAQ** (`<details>` with serif +/− toggle).
- **Journey panel** (glass): header, checklist steps with dot states, illustrative footnote.
- **Forms**: solid pearl card, step indicator + progress bar, labels above fields, hint text, inline `role=alert` errors with `aria-invalid`, error summary card with focus move, upload drop area with filename/size, preview progress, 44px controls, pill radio choices with checked tint.
- **Tables**: solid, caption, uppercase micro headers, tabular numeric alignment, wrapping cells, horizontal scroll wrapper on small screens, status badges = dot + label.
- **Dashboards**: sidebar with active pill, KPI tiles, action queue, horizontal bar chart with paired value table, funnel with labelled bars, preview ribbon for sample data.
- **Badges**: ok/warn/err/info/mute (bg+text pairs above), always paired with text.

## Do's and Don'ts
- Do keep gold as line/fill and `#896519` as text gold. Do keep glass to nav + hero/pilot panels.
- Do pair every chart with a value table; keep status text next to colour.
- Don't use gold for paragraphs, don't stack blurred containers, don't nest cards, don't use emoji icons, don't add gradient text or decorative blobs, don't invent metrics or testimonials.
- Don't use pill shapes for large containers; don't exceed ~24px radius; don't animate on scroll.
