# LokSuno Design System (`DESIGN.md`)

Phase 1 global visual foundation inspired by the **Vercel Geist Design System** — minimalist, monochromatic, precise, accessible, and enterprise-grade. Preserves LokSuno’s identity, branding, routes, accessibility settings, and English/Hindi/Marathi localization.

---

## 1. Design Philosophy

- **Monochromatic first:** Near-black/white surfaces and hairline borders carry structure; color is reserved for semantic status, focus rings, links, and data comparisons.
- **Whitespace & typography:** Hierarchy comes from Geist typography, weight, spacing, and alignment — never heavy shadows, glassmorphism, neon accents, or decorative gradients.
- **Borders before shadows:** Separate cards and regions with `1px` neutral borders. Reserve shadows for floating layers (popovers, dropdowns, dialogs).
- **Accessible by default:** Target WCAG 2.2 AA (`≥ 4.5:1` normal text, `≥ 3:1` large text and meaningful UI boundaries). Never rely on color alone to convey status.

## 2. Theme Architecture

Controlled via `html[data-theme]` and `ThemeProvider` (`src/theme/ThemeContext.tsx`, storage key `loksuno.theme_preference`). A pre-paint script in `index.html` prevents flash of the wrong theme and syncs `color-scheme` and `<meta name="theme-color">`.

| Identifier | Appearance | Purpose |
| --- | --- | --- |
| `html[data-theme="staff"]` | Geist Light (`color-scheme: light`) | Default operational workspace for officers & admins |
| `html[data-theme="citizen"]` | Geist Light (`color-scheme: light`) | Shared light identity with `--ls-control-min-height: 44px` token for touch clarity |
| `html[data-theme="graphite"]` | Geist Dark (`color-scheme: dark`) | Pure achromatic dark workspace (no navy/blue-gray tint) |

Accessibility attributes managed by `AccessibilityProvider` (`src/accessibility/`) remain authoritative:
- `data-text-size="small" | "normal" | "large"` (`14px` / `16px` / `18px` root)
- `data-high-contrast="true" | "false"`
- `data-reduced-motion="true" | "false"` plus `@media (prefers-reduced-motion: reduce)`

## 3. Source Files

- [tokens.css](./src/styles/tokens.css) — Layer 1 primitives (neutral/functional ramps, spacing, radii, motion)
- [typography.css](./src/styles/typography.css) — Font stacks, type scale, `.ls-*` typographic utilities, Devanagari safety
- [utilities.css](./src/styles/utilities.css) — Restrained motion utilities, `::selection`, caret/placeholder, native `<select>` dark mode fix, thin scrollbars
- [index.css](./src/index.css) — Tailwind CSS v4 `@import`, `@custom-variant dark`, `@theme inline`, Layer 2 semantic tokens (`staff`, `citizen`, `graphite`), status/chart tokens, Layer 3 legacy aliases, accessibility overrides
- [main.tsx](./src/main.tsx) — Self-hosted `@fontsource-variable/*` imports (no runtime CDN)

## 4. Color Tokens

### Primitive Neutral Scale (`src/styles/tokens.css`)
`--ls-neutral-0` (`#FFFFFF`), `50` (`#FAFAFA`), `100` (`#F5F5F5`), `150` (`#F0F0F0`), `200` (`#EAEAEA`), `250` (`#E5E5E5`), `300` (`#D4D4D4`), `400` (`#A3A3A3`), `500` (`#737373`), `600` (`#666666`), `700` (`#404040`), `750` (`#333333`), `775` (`#292929`), `800` (`#262626`), `850` (`#1F1F1F`), `875` (`#1A1A1A`), `900` (`#171717`), `925` (`#111111`), `950` (`#0A0A0A`), `1000` (`#000000`).

### Semantic Surfaces, Text, Borders & Actions

| Role | Token | Light (`staff` / `citizen`) | Dark (`graphite`) |
| --- | --- | --- | --- |
| Canvas | `--ls-canvas` | `#FAFAFA` | `#000000` |
| Primary surface | `--ls-surface` | `#FFFFFF` | `#0A0A0A` |
| Elevated / secondary | `--ls-surface-elevated` / `--ls-surface-secondary` | `#FFFFFF` / `#FAFAFA` | `#111111` |
| Subtle / muted surface | `--ls-surface-subtle` / `--ls-surface-muted` | `#F5F5F5` / `#F0F0F0` | `#171717` / `#1A1A1A` |
| Hover / active / selected | `--ls-hover` / `--ls-active` / `--ls-selected` | `#F2F2F2` / `#EBEBEB` / `#EBEBEB` | `#1F1F1F` / `#262626` / `#262626` |
| Primary text / heading | `--ls-ink` / `--ls-heading` | `#171717` / `#0A0A0A` | `#EDEDED` / `#FFFFFF` |
| Secondary text | `--ls-ink-secondary` | `#666666` (5.5:1+ on light) | `#A1A1A1` (6.9:1+ on dark) |
| Muted text | `--ls-muted` | `#6B6B6B` (WCAG AA 4.89:1 on `#F5F5F5`) | `#A1A1A1` (6.9:1+ on dark) |
| Disabled text | `--ls-disabled-fg` | `#A3A3A3` | `#737373` |
| Divider / default / strong border | `--ls-divider` / `--ls-border` / `--ls-border-strong` | `#EAEAEA` / `#E5E5E5` / `#D4D4D4` | `#262626` / `#292929` / `#404040` |
| Interactive border | `--ls-border-interactive` | `#8A8A8A` (WCAG 1.4.11 ≥ 3:1) | `#666666` (3.45:1) |
| Primary action | `--ls-brand` / `--ls-brand-hover` / `--ls-on-brand` | `#171717` / `#383838` / `#FFFFFF` | `#EDEDED` / `#D4D4D4` / `#0A0A0A` |
| Secondary action | `--ls-secondary-bg` / `-hover` / `-fg` / `-border` | `#FFFFFF` / `#F5F5F5` / `#171717` / `#E5E5E5` | `#0A0A0A` / `#1F1F1F` / `#EDEDED` / `#333333` |
| Focus ring | `--ls-focus-ring` | `#0070F3` (4.36:1+ vs canvas) | `#52A8FF` (7.9:1+ vs surface) |
| Link | `--ls-link` | `#0068D6` (5.09:1+ vs canvas) | `#52A8FF` (7.9:1+ vs surface) |
| Selection | `--ls-selection-bg` / `--ls-selection-fg` | `#CCE4FF` / `#0A0A0A` | `#1A3B5D` / `#FFFFFF` |

> **Accessibility adjustments vs raw baseline:** Light `--ls-muted` is `#6B6B6B` (instead of `#737373`) so muted copy passes AA `4.5:1` even on `--ls-surface-subtle` (`#F5F5F5`). Light `--ls-border-interactive` is `#8A8A8A` (instead of `#A3A3A3`) so interactive control borders satisfy WCAG 1.4.11 (`≥ 3:1`).

## 5. Semantic Status Tokens

Every tone exposes `-fg`, `-bg`, `-border`, `-icon`, and `-hover-bg`:

| Tone | Light (`fg` / `bg` / `border`) | Dark (`fg` / `bg` / `border`) | Contrast (fg/bg) |
| --- | --- | --- | --- |
| `neutral` | `#525252` / `#F5F5F5` / `#E5E5E5` | `#CFCFCF` / `#1C1C1C` / `#333333` | 7.17:1 / 10.94:1 |
| `info` | `#0057B8` / `#EAF3FF` / `#B9D8FF` | `#7AC1FF` / `#0B1D33` / `#1E426E` | 6.14:1 / 8.81:1 |
| `success` | `#137333` / `#EAF8EF` / `#B7E4C7` | `#6EE7A0` / `#0C2116` / `#1C4A30` | 5.43:1 / 10.93:1 |
| `warning` | `#92400E` / `#FFF5DF` / `#F4D39A` | `#FCD37D` / `#271B08` / `#5A3E11` | 6.54:1 / 11.84:1 |
| `danger` | `#B42318` / `#FEECEC` / `#F5B9B9` | `#FF9A9A` / `#2A1010` / `#632323` | 5.77:1 / 8.76:1 |

Domain status aliases map onto those semantic tokens: `--ls-status-pending-*` (`neutral`), `--ls-status-in-progress-*` (`info`), `--ls-status-resolved-*` (`success`), `--ls-status-overdue-*` (`danger`), `--ls-status-critical-*` (`danger`), `--ls-status-escalated-*` (`warning`).

## 6. Chart & Data Visualization Tokens

Use `--ls-chart-series-1` through `--ls-chart-series-6`, plus `--ls-chart-positive`, `--ls-chart-negative`, `--ls-chart-warning`, `--ls-chart-grid`, `--ls-chart-axis`, `--ls-chart-label`, `--ls-chart-tooltip-{bg,fg,border,shadow}`, `--ls-chart-legend`, `--ls-chart-area-fill`, and `--ls-chart-reference`.

| Series | Light | Dark |
| --- | --- | --- |
| 1 (Primary) | `#171717` | `#EDEDED` |
| 2 (Blue) | `#0070F3` | `#52A8FF` |
| 3 (Green) | `#16A34A` | `#4ADE80` |
| 4 (Amber) | `#D97706` | `#FBBF24` |
| 5 (Purple) | `#7C3AED` | `#A78BFA` |
| 6 (Red) | `#DC2626` | `#F87171` |

Prefer monochrome charts (`--ls-chart-series-1`) for single-series metrics.

## 7. Typography

- **Sans (`--ls-font-sans`):** `"Geist Variable", "Noto Sans Devanagari Variable", system-ui, ...`
- **Mono (`--ls-font-mono`):** `"Geist Mono Variable", ui-monospace, SFMono-Regular, ...`
- **Self-hosted via:** `@fontsource-variable/geist`, `@fontsource-variable/geist-mono`, `@fontsource-variable/noto-sans-devanagari` (zero runtime CDN requests).
- **Utility classes:** `.ls-display-hero` (36→48→64px / 600), `.ls-page-title` (24→28px / 600), `.ls-section-title` (20px / 600), `.ls-card-title` (16px / 500), `.ls-subsection-title` (14px / 500), `.ls-body-lg` (16px / 400), `.ls-body` (14px / 400), `.ls-body-sm` (13px / 400), `.ls-caption` (12px / 400), `.ls-button-text` (14px / 500), `.ls-kpi-value` (30px / 500 / tabular), `.ls-mono` (13px / tabular), `.ls-tabular`, `.ls-serif` (aliased to Geist).
- **Devanagari:** `:lang(hi)` and `:lang(mr)` headings reset `letter-spacing: 0` and increase `line-height: 1.3` to prevent clipped matras.

## 8. Spacing, Radii, Shadows & Motion

- **Spacing scale:** `--ls-space-{0,0-5,1,1-5,2,3,4,5,6,8,10,12,16,20,24}` (`0`–`96px`). Responsive semantic spacing: `--ls-space-page-x` (`16→24→32px`), `--ls-space-section-gap` (`20→24→32px`), `--ls-space-card-p` (`16→20→24px`), `--ls-space-form-gap` (`16px`).
- **Radii:** `--ls-radius-none` (`0`), `xs` (`4px`), `sm`/`button`/`input`/`badge`/`tooltip`/`control` (`6px`), `md`/`dropdown` (`8px`), `lg`/`card`/`panel` (`10px`), `xl`/`dialog` (`12px`), `full` (`9999px`).
- **Shadows:** `--ls-shadow-none`, `xs`, `sm`, `md`, `popover` (dropdown), `dialog`, `floating`. Dark variants use deeper black alphas anchored by hairline borders.
- **Motion:** `--ls-duration-{instant,fast,standard,moderate,slow,extended}` (`0`, `100`, `150`, `200`, `250`, `300ms`) with `--ls-ease-{standard,enter,exit}`. Utilities: `.ls-transition-color`, `.ls-transition-surface`, `.ls-transition-opacity`, `.ls-transition-interactive`, `.ls-overlay-enter`, `.ls-overlay-exit`. Never use `transition: all`.

## 9. Tailwind CSS v4 Utilities (`@theme inline`)

Standard Tailwind classes (`bg-white`, `bg-black`, default palettes/spacing) remain untouched. New semantic utilities update automatically with `html[data-theme]`:

- Surfaces: `bg-canvas`, `bg-surface`, `bg-surface-elevated`, `bg-surface-secondary`, `bg-surface-subtle`, `bg-surface-muted`, `bg-surface-hover`, `bg-surface-active`, `bg-surface-selected`
- Text: `text-foreground`, `text-heading`, `text-secondary`, `text-muted`, `text-disabled`, `text-inverse`, `text-brand`, `text-link`
- Borders: `border-border-default`, `border-border-subtle`, `border-border-strong`, `border-border-interactive`
- Actions: `bg-primary`, `hover:bg-primary-hover`, `active:bg-primary-active`, `text-primary-foreground`
- Status: `bg-success-bg`, `text-success`, `border-success-border` (same pattern for `info`, `warning`, `danger`)
- Radii & shadows: `rounded-control`, `rounded-card`, `rounded-dialog`, `rounded-dropdown`, `shadow-ls-xs`, `shadow-ls-sm`, `shadow-ls-md`, `shadow-ls-dropdown`, `shadow-ls-dialog`
- Dark variant: `dark:*` binds to `html[data-theme="graphite"]` via `@custom-variant dark`.

## 10. Usage Example

```tsx
<section className="rounded-card border border-border-default bg-surface p-6">
  <h2 className="ls-section-title">Grievance Inbox</h2>
  <p className="ls-body-sm mt-1">
    Reference <span className="ls-mono">LS-2026-0042</span>
  </p>
  <button className="mt-4 rounded-control bg-primary px-4 py-2 text-sm font-medium text-primary-foreground ls-transition-color hover:bg-primary-hover">
    Review Case
  </button>
</section>
```

## 11. Legacy Variable Compatibility

All legacy `--ls-*` tokens resolve through semantic aliases in `src/index.css`:

- Surfaces/text/borders: `--ls-surface-paper`, `--ls-surface-alt`, `--ls-panel`, `--ls-ink-muted`, `--ls-focus`, `--ls-border`, `--ls-divider`
- Legacy brand ramp: `--ls-brand-900` → `--ls-ink`, `--ls-brand-800` / `600` → `--ls-brand`, `--ls-brand-700` → `--ls-brand-hover`, `--ls-brand-100` → `--ls-selected`, `--ls-brand-50` → `--ls-hover`
- Legacy status/misc: `--ls-warning`, `--ls-danger`, `--ls-danger-fg`, `--ls-danger-soft`, `--ls-info`, `--ls-accent-gold`
- Legacy radii/motion: `--ls-radius-control`, `--ls-radius-panel`, `--ls-duration-{hover,menu,dialog,sidebar,panel}`

All 9 previously undefined `--ls-*` references found in `src/` (`--ls-danger-fg`, `--ls-danger-soft`, `--ls-focus`, `--ls-ink-muted`, `--ls-panel`, `--ls-radius-lg`, `--ls-radius-md`, `--ls-surface-alt`, `--ls-surface-muted`) are now defined globally. Scoped tokens (`--ls-split-left` in `WorkspaceGrid.tsx`, `--ls-login-ink`/`--ls-font-ui`/`--ls-font-display` in `SignalLogin.css`) remain untouched until Phase 2+.

## 12. Reusable Components & Icon System (Phase 2)

### Class Composition Helper
- `src/lib/cn.ts` — `cn(...inputs)` wrapping `clsx` + `tailwind-merge`.

### Professional Icon System (`lucide-react@1.97.0`)
- Standard stroke width: `1.75` (`DEFAULT_ICON_STROKE` in [iconSizes.ts](./src/components/icons/iconSizes.ts)).
- Optical sizes (`ICON_SIZE`): `xs: 12`, `sm: 14`, `md: 16`, `nav: 18`, `section: 20`, `feature: 24`, `empty: 36`, `hero: 44`.
- Always use static named imports from `lucide-react` (never namespace imports or unbounded string registries).
- Decorative icons and icons adjacent to visible labels use `aria-hidden="true"` + `shrink-0`. Icon-only controls require a localized `aria-label` (via `IconButton`'s `label` prop).
- Compatibility wrappers preserving all existing exports:
  - [Icons.tsx](./src/components/Icons.tsx) — `CloseIcon`, `SearchIcon`, `ChevronDownIcon`, `ChevronLeftIcon`, `CheckIcon`, `InfoIcon`, `AlertTriangleIcon`, `AlertCircleIcon`, `MenuIcon`, `HelpCircleIcon`, `ShieldIcon`, `MicIcon`, `PaperclipIcon`, `MapPinIcon`, `BellIcon`, `CheckCircleIcon`, `MailIcon`, `LogOutIcon`, `SpinnerIcon`.
  - [NavIcons.tsx](./src/components/NavIcons.tsx) — all 21 `NavIcon*` exports (`18px`, stroke `1.75`).
  - [statusIcons.tsx](./src/components/icons/statusIcons.tsx) — typed `StatusIcon` and `ToneIcon` components.
- Special-purpose SVGs retained intentionally: `LokSunoLogo`, Google OAuth badges, `EcosystemWorkflowDiagram`, `NandedSkylineArtwork`, `PublicCivicIllustration`, 3D scenes, geographic taluka/city maps, and `PixelOfficeCanvas`.

### Shared UI Primitives (`src/components/ui/index.ts`)
- **`Button` & `IconButton` ([Button.tsx](./src/components/ui/Button.tsx)):**
  - Variants: `primary` (near-black/white light, inverted dark), `secondary`, `outline`, `ghost`, `danger` (accessible light/dark contrast).
  - Sizes: `sm` (`min-h-8`), `md` (`min-h-9`), `lg` (`min-h-11`). Supports `loading`, `loadingText`, `fullWidth`, `leadingIcon`, `trailingIcon`.
- **`FormField`, `Input`, `Textarea`, `Select` ([FormField.tsx](./src/components/ui/FormField.tsx)):**
  - `Input` adds optional `leadingIcon` / `trailingIcon`. `Select` renders an accessible Lucide `ChevronDown` affordance. Errors show inline `CircleAlert`.
- **`SearchInput` & `SearchableSelect` ([SearchCombobox.tsx](./src/components/ui/SearchCombobox.tsx)):**
  - Leading `Search`, clear `X`, dropdown `ChevronDown`, selected `Check`, empty `SearchX`, loading `SpinnerIcon`.
- **`DataTable`, `Toolbar`, `ContextualSelector` ([DataTable.tsx](./src/components/ui/DataTable.tsx)):**
  - Sort indicators use Lucide `ArrowUpDown` / `ArrowUp` / `ArrowDown` (replacing Unicode arrows). `ContextualOption` accepts optional `icon`.
- **`StatusBadge` ([StatusBadge.tsx](./src/components/ui/StatusBadge.tsx)) & `StatusPill` ([StatusPill.tsx](./src/components/StatusPill.tsx)):**
  - Compact `6px` badge radius with typed Lucide `ToneIcon` / `StatusIcon` + text labels (never color alone).
- **`ModalDialog` & `ConfirmDialog` ([Dialog.tsx](./src/components/ui/Dialog.tsx)), `Drawer` ([Drawer.tsx](./src/components/ui/Drawer.tsx)), `Popover` / `ActionMenu` / `Tooltip` ([Popover.tsx](./src/components/ui/Popover.tsx)):**
  - Elevated Geist surfaces, hairline borders, `overscroll-contain` scroll bodies, `ls-overlay-enter` transitions, optional `icon` headers, `separatorBefore` on `ActionMenuItem`.
- **`InlineNotice` & `ToastRegion` ([Toast.tsx](./src/components/ui/Toast.tsx)):**
  - Uses `ToneIcon` + `CloseIcon` dismiss action with semantic tinted surfaces and live regions.
- **`Card`, `MetricCard`, `EmptyState`, `Skeleton`, `SkeletonText`, `MetadataItem` ([Card.tsx](./src/components/ui/Card.tsx)):**
  - Reusable Geist surface, KPI, empty-state, metadata, and skeleton primitives.
- **System States ([SystemStates.tsx](./src/components/SystemStates.tsx)):**
  - `LoadingStateCard`, `EmptyStateCard`, `UnavailableStateCard`, `ErrorStateCard` (`401`/`403`/`404`/`429`/`500`/`503`/`offline`), and `HumanSupportQueueCard` with contextual Lucide icons and shared `Button` actions.

## 13. Application Shell, Navigation & Command Palette (Phase 3)

### Shell Architecture ([WorkspaceShell.tsx](./src/components/WorkspaceShell.tsx))
- **Desktop sidebar:** Solid `--ls-surface` with hairline `border-r border-[var(--ls-divider)]`. Non-staff pinned width `248px` (collapsed `60px`, persisted in `loksuno_sidebar_collapsed` via `PanelLeftClose`/`PanelLeftOpen`). Staff workspaces (`/officer`, `/admin`) use the hover/keyboard-focus rail (`w-[60px]` collapsed ↔ `w-[300px]` expanded).
- **Active nav states:** Subtle `--ls-selected` surface, `--ls-heading` foreground, `font-medium`, `aria-current="page"` (no thick colored left bars).
- **Icons:** Standardized `18px` Lucide icons (`19px` when collapsed) via [NavIcons.tsx](./src/components/NavIcons.tsx), mapped distinctly across `officerNav.ts`, `adminNav.ts`, and `citizenNav.ts`.
- **Breadcrumbs:** Structured `ChevronRight`-separated `<nav aria-label="Breadcrumb">` with muted parents and `--ls-ink` current page.
- **Page header:** `.ls-page-title` (`24–28px`, weight `600`) paired with right-aligned `headerAction` and utility controls (`Search` trigger, `OfficerModeSwitcher`, `EmergencyCallButton`, `LanguageSelector`, `ThemeToggle`, profile dropdown).
- **Mobile drawer:** `min(300px, 88vw)`, `--ls-surface-elevated`, `overscroll-contain`, focus trap + Escape close + `X` `IconButton`.

### Theme Toggle ([ThemeToggle.tsx](./src/components/ThemeToggle.tsx))
- Presentation-only `Sun`/`Moon` toggle wired directly to `useTheme()` (`loksuno.theme_preference`). Supports `variant="icon"` (headers) and `variant="menu-item"` (account dropdowns).

### Command Palette ([WorkspaceCommandPalette.tsx](./src/components/WorkspaceCommandPalette.tsx))
- Frontend-only keyboard navigation palette (`Ctrl+K` / `⌘K`, `ArrowUp`/`ArrowDown`, `Enter`, `Escape`) searching strictly the already-authorized navigation items exposed by `WorkspaceShell` (`effectiveNavItems`, `extraNavItems`, `effectiveUserMenuItems`). Zero backend calls, zero destructive commands.

### Public & Citizen Layouts
- **[PublicLayout.tsx](./src/layouts/PublicLayout.tsx):** Flat Geist header (`min-h-14`, hairline bottom border on scroll), `LanguageSelector`, `ThemeToggle`, primary `Sign in` CTA, mobile drawer with `X` close, semantic `Emergency 112` footer link.
- **[PortalLayout.tsx](./src/layouts/PortalLayout.tsx):** Citizen Geist header with `AgentCallButton`, `EmergencyCallButton`, `LanguageSelector`, `ThemeToggle`, upgraded account dropdown (`Profile`, `Settings & Privacy`, `ThemeToggle`, `LogOut`), `InlineNotice` preference error banner, and safe-area-aware mobile bottom nav bar.
- **[OfficerModeSwitcher.tsx](./src/features/officer-portal/OfficerModeSwitcher.tsx):** Geist segmented control (`LayoutDashboard` Manual / `Network` Agentic) backed by Phase 2 `ModalDialog` + `Button` confirmation (zero continuous ping animation).

## 14. Rules for Future Phases (Phase 4+)

1. Build officer, admin, contractor, and AI portal page content inside the Phase 3 shell using Phase 2 primitives (`Card`, `MetricCard`, `DataTable`, `Button`, `StatusBadge`).
2. Replace remaining feature-level `bg-white`, `slate-*`, `blue-*`, hex colors, and arbitrary radii/shadows incrementally with semantic tokens.
3. Migrate remaining inline SVGs in `CitizenSupportCompanion.tsx` and native action buttons to shared `Button`/`IconButton` + `lucide-react` during feature portal phases.
4. Use `recharts` (`3.11.3`) styled with `--ls-chart-*` tokens; never fabricate live metrics or agent events.
5. Preserve all component APIs, routes, auth guards, backend contracts, localization, and accessibility modes.

---

## 15. PERMANENT PROTECTED VISUAL EXPERIENCES

These three visual experiences are **permanently protected** from redesign across all current and future phases:

1. **Public homepage before sign-in** (`src/features/public/HaldenLandingPage.tsx`, `HaldenLandingPage.css`, and its landing artwork/animations): Never redesign its layout, navbar, hero, typography, buttons, palette, imagery, or GSAP/Anime.js/Three.js animations.
2. **Live Office 3D map** (`src/features/officer-portal/operations/*`, `AgenticDigitalTwin3D.tsx`, and the 3D scene inside `AgenticCommandCenterPage.tsx`): Never alter 3D geometry, buildings, roads, textures, lighting, camera, coordinates, agent positions/animations, or place new overlays over the scene. Only independent surrounding UI panels may be styled.
3. **Admin Live Office 2D agentic view** (`src/features/agent-operations/pixel-workspace/PixelOfficeCanvas.tsx` and its canvas assets/rendering/sprites): Never alter pixel artwork, floor plan, agent sprites, movement, replay visualization, or canvas dimensions. Only independent surrounding controls/inspectors may be styled.
4. **Indirect regression rule:** Global CSS, shared primitives, theme tokens, and container layout rules must not indirectly change these three experiences.
5. **Restoration rule:** Confirm unintended redesign edits against the trusted pre-redesign baseline (`e2525ef` on `best-frontend`) and restore only those regressions without discarding unrelated work.
