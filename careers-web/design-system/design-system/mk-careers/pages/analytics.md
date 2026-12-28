# Analytics Page Overrides

> **PROJECT:** MK Careers
> **Generated:** 2026-12-28 14:57:55
> **Page Type:** Dashboard / Data View

> ⚠️ **IMPORTANT:** Rules in this file **override** the Master file (`design-system/MASTER.md`).
> Only deviations from the Master are documented here. For all other rules, refer to the Master.

---

## Page-Specific Rules

### Layout Overrides

- **Max Width:** 1400px or full-width
- **Grid:** 12-column grid for data flexibility
- **Sections:** Hero > Step 1 (problem) > Step 2 (solution) > Step 3 (action) > CTA progression

### Spacing Overrides

- **Content Density:** High — optimize for information display

### Typography Overrides

- No overrides — use Master typography

### Color Overrides

- **Strategy:** Step colors: 1 (Red/Problem), 2 (Orange/Process), 3 (Green/Solution). CTA: Brand color

### Component Overrides

- Avoid: Present 150-300ms or any cutoff as a universal requirement
- Avoid: Treat one unit or minimum as universal across platforms
- Avoid: Load everything upfront

---

## Page-Specific Components

- No unique components for this page

---

## Recommendations

- Effects: Hover tooltips, chart zoom on click, row highlighting on hover, smooth filter animations, data loading spinners
- Animation: Use shared motion tokens and test that feedback stays responsive
- Touch: Use 44pt on iOS and 48dp on Android; for web use the separate WCAG Target Size rule
- Performance: Lazy load below-fold images and content
- CTA Placement: Each step: mini-CTA. Final: main CTA
