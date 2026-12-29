# BistroOps — Design System (`DESIGN.md`)

A warm, editorial Indian restaurant SaaS design system combining hospitality warmth with crisp, touch-ready operational ergonomics.

## Inspiration Synthesis

- **`anthropics/skills` (`frontend-design/SKILL.md`)** — Intentional visual point of view, expressive heading/body font pairing, restrained palette, avoiding generic card-grid "AI slop."
- **`VoltAgent/awesome-design-md` (`Claude` & `Airbnb` `DESIGN.md`)** — Warm paper canvas, tactile hairline borders, generous whitespace, photography-led food discovery, pill filters, crisp focus states.
- **`pbakaus/impeccable`** — Strict contrast ratios (WCAG AA+), elimination of nested card soup, clear typographic hierarchy, real data density without visual clutter, keyboard accessibility.
- **Toast POS & Petpooja** — Large touch targets (`>= 40px` POS controls), persistent order rail, fast category switching, unambiguous veg/non-veg/spicy Indian dietary markers, immediate kitchen status actions.
- **OpenTable** — Calm slot availability feedback, capacity-first table visualization, frictionless reservation confirmation and lookup.

## Color Tokens

| Token | Hex | Role |
| :--- | :--- | :--- |
| `--bg` | `#F8F6F1` | Warm linen page canvas |
| `--surface` | `#FFFFFF` | Primary card, panel, and dialog surface |
| `--surface-soft` | `#F2EFE8` | Subtle table headers, recessed controls |
| `--secondary` | `#EAE5DB` | Secondary fills, inactive chips, hairlines |
| `--border` | `#DDD6C8` | 1px structural borders |
| `--primary` | `#24372F` | Deep forest green — sidebar, primary brand authority |
| `--primary-hover` | `#1B2A24` | Hover/active state for primary elements |
| `--accent` | `#C96F45` | Terracotta spice — primary CTAs, active indicators, key metrics |
| `--accent-hover` | `#B05B35` | Hover state for terracotta actions |
| `--text` | `#252923` | High-contrast olive-charcoal body & heading ink |
| `--muted` | `#62685F` | Secondary captions, metadata, table labels |
| `--success` | `#39845B` | Available tables, in-stock, veg indicator, completed |
| `--warning` | `#D99A37` | Low stock, pending/preparing states |
| `--danger` | `#C64F45` | Out of stock, occupied, non-veg/spicy markers, cancel |

## Typography

- **Headings**: `Manrope` (`600`–`700` weight, tight tracking `-0.025em`)
- **Body & UI Controls**: `DM Sans` (`400`–`600` weight, comfortable `1.5` line-height, `tabular-nums` for all prices, quantities, and KPI numbers)

## Layout & Navigation

- **App Shell**: Fixed collapsible left sidebar (`248px` expanded / `76px` collapsed, slide-over drawer on mobile `< 960px`) in Deep Forest `#24372F`, paired with a sticky `64px` top header bar showing the page title, breadcrumbs/subtitle, contextual actions, and signed-in user status.
- **Photography**: Consistent `4:3` aspect ratio with `object-fit: cover` for authentic Indian dish photos, lazy loading, subtle zoom on hover, and graceful branded SVG fallback if an image is missing.
- **Spacing & Radii**: `4px`/`8px` spacing scale; `10px–12px` card radii, `8px` button/input radii, `999px` only for status badges and category pills. No excessive gradients or glassmorphism.
