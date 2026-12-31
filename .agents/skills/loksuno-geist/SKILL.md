---
name: loksuno-geist
description: Design and redesign LokSuno frontend pages, dashboards, buttons, charts, forms, layouts, navigation, tables and reusable components using Vercel Geist design principles. Apply to all frontend UI UX styling, visual consistency, accessibility and theme implementation tasks.
---

# LokSuno Geist Design System

## Primary objective

Transform LokSuno into a sophisticated, minimalist, premium enterprise application inspired by Vercel's Geist Design System.

Every screen must look like part of one professionally designed product.

The application is a public grievance redressal platform with citizen, officer, administrative, contractor, analytics and AI-powered interfaces.

Preserve LokSuno's original identity, branding, functionality and purpose.

## Official design references

Use these as primary visual references:

- https://vercel.com/geist/introduction
- https://vercel.com/geist/colors
- https://vercel.com/geist/typography
- https://vercel.com/geist/button
- https://vercel.com/geist/input
- https://vercel.com/geist/badge
- https://vercel.com/geist/icons
- https://vercel.com/geist/table
- https://vercel.com/
- https://github.com/vercel/geist-font

Use relevant official documentation whenever available.

Use Vercel's dashboard visual principles for internal application interfaces.

Note: The existing public homepage before sign-in (`HaldenLandingPage.tsx`), the Live Office 3D map, and the Admin Live Office 2D agentic view (`PixelOfficeCanvas.tsx`) are **permanently protected** — see **PERMANENT PROTECTED VISUAL EXPERIENCES** below.

Implement original components and styling.

Do not copy Vercel trademarks, logos, proprietary assets or private source code.

## Design philosophy

The design must be:

- Minimalist
- Monochromatic
- Premium
- Professional
- Precise
- Functional
- Accessible
- Consistent
- Responsive
- Data-oriented
- Enterprise-grade

Prioritize whitespace, typography, alignment, contrast, visual hierarchy and subtle interaction feedback.

Avoid generic AI-generated UI aesthetics.

## Prohibited visual patterns

Avoid:

- Excessive gradients
- Excessive glassmorphism
- Excessive shadows
- Neon-colored interfaces
- Random colorful cards
- Rainbow charts
- Excessive rounded corners
- Large decorative icons
- Emojis used as UI icons
- Unnecessary background blobs
- Excessive animations
- Oversized dashboard headings
- Inconsistent spacing
- Unnecessary nested cards
- Decorative statistics without purpose
- Unnecessary floating elements
- Inconsistent button styles
- Different design systems between pages

## Light theme tokens

Use these as the project's Geist-inspired baseline.

- Canvas: `#FAFAFA`
- Surface: `#FFFFFF`
- Elevated surface: `#FFFFFF`
- Subtle surface: `#F5F5F5`
- Hover surface: `#F2F2F2`
- Selected surface: `#EBEBEB`
- Primary text: `#171717`
- Secondary text: `#666666`
- Muted text: `#737373`
- Border: `#EAEAEA`
- Strong border: `#D4D4D4`
- Primary action: `#171717`
- Primary action hover: `#383838`
- Primary action text: `#FFFFFF`
- Focus ring: `#0070F3`

## Dark theme tokens

- Canvas: `#000000`
- Surface: `#0A0A0A`
- Elevated surface: `#111111`
- Subtle surface: `#171717`
- Hover surface: `#1F1F1F`
- Selected surface: `#262626`
- Primary text: `#EDEDED`
- Secondary text: `#A1A1A1`
- Muted text: `#A1A1A1`
- Border: `#292929`
- Strong border: `#404040`
- Primary action: `#EDEDED`
- Primary action hover: `#D4D4D4`
- Primary action text: `#0A0A0A`
- Focus ring: `#52A8FF`

## Semantic colors

Use restrained semantic colors.

- Blue: Information, active processes, links.
- Green: Resolved grievances, successful operations.
- Amber: Warnings, approaching SLA deadlines.
- Red: Errors, overdue grievances, critical actions.
- Gray: Pending, inactive and neutral states.

Ensure accessible foreground/background combinations.

Never rely on color alone to communicate status.

## Theme architecture

Reuse existing `--ls-*` CSS variables.

Preserve existing theme identifiers:

- `staff`
- `citizen`
- `graphite`

Use a shared visual identity for `staff` and `citizen`.

Use `graphite` for the dark appearance.

Citizen interfaces may use larger text, controls and spacing.

Avoid creating multiple conflicting theme systems.

Replace hardcoded presentation colors with semantic tokens during the actual redesign phase.

## Typography

- Primary font: `Geist Variable`
- Monospace font: `Geist Mono Variable`
- Include suitable Devanagari fallback fonts (`Noto Sans Devanagari Variable`) for Marathi and Hindi content.

Typography scale:

- Landing hero: 56-72px, weight 600
- Page heading: 24-30px, weight 600
- Section heading: 18-20px, weight 600
- Card heading: 14-16px, weight 500
- Body: 14-16px, weight 400
- Table text: 14px, weight 400
- Supporting text: 13px, weight 400
- Button text: 14px, weight 500
- KPI values: 28-32px, weight 500

Use monospace for grievance IDs, timestamps, technical identifiers and reference numbers where appropriate.

Use tabular numbers for analytics.

Maintain readable line heights.

## Spacing system

Use a consistent spacing scale:

- `4px`
- `8px`
- `12px`
- `16px`
- `20px`
- `24px`
- `32px`
- `40px`
- `48px`
- `64px`

- Desktop page padding: 24-32px
- Mobile page padding: 16px
- Card padding: 20-24px
- Section spacing: 24-32px
- Form spacing: 16px

## Borders and shadows

Use subtle 1px neutral borders.

- Button radius: 6px
- Input radius: 6px
- Card radius: 10-12px
- Dialog radius: 12px

Prefer subtle borders.

Use shadows selectively for floating elements, dropdowns, menus and dialogs.

## Buttons

Implement consistent button variants:

- Primary
- Secondary
- Outline
- Ghost
- Destructive
- Icon-only
- Loading
- Disabled

Primary buttons should use near-black backgrounds with white text in light mode.

Invert appropriately for dark mode.

Button sizes:

- Small: 32px
- Default: 36-40px
- Large: 44-48px

Preserve existing `Button` and `IconButton` APIs.

Provide accessible labels for icon-only buttons.

## Icons

Use `lucide-react` as the standard icon library.

- Navigation icons: 18px
- Action icons: 16px
- Contextual icons: 20-24px
- Stroke width: 1.5-2

Replace inconsistent decorative icons and emojis.

Use meaningful icons consistently throughout the app.

Suggested mappings:

- Dashboard: `LayoutDashboard`
- Grievances: `Inbox`
- Departments: `Building2`
- Officers: `Users`
- AI agents: `Bot`
- Analytics: `ChartNoAxesCombined`
- Work orders: `ClipboardList`
- Locations: `MapPin`
- Deadlines: `Timer`
- Notifications: `Bell`
- Audit history: `History`
- Resolution: `CircleCheck`
- Settings: `Settings2`
- Search: `Search`
- Filters: `SlidersHorizontal`
- More actions: `Ellipsis`
- Logout: `LogOut`

Verify that each icon exists in the installed version.

## Navigation

Implement restrained Vercel-inspired navigation.

Use:

- Clean workspace header
- Compact navigation
- Appropriate sidebar or horizontal tabs
- Refined active indicators
- Search interface
- Notification controls
- Profile dropdown
- Breadcrumbs
- Responsive mobile navigation

Preserve existing navigation routes and permissions.

## Data tables

Use professional compact tables with:

- Subtle horizontal dividers
- Muted column headings
- Comfortable row heights
- Row hover states
- Compact status badges
- Aligned numerical data
- Existing sorting functionality
- Existing filtering functionality
- Responsive overflow handling
- Consistent pagination

Avoid excessive grid borders.

## Charts and analytics

Use Recharts for new chart implementations where appropriate.

Design charts inspired by Vercel Analytics.

Use:

- Subtle grid lines
- Thin axes
- Restrained chart colors
- Geist typography
- Custom tooltips
- Minimal legends
- Responsive containers
- Tabular numeric labels
- Accessible descriptions
- Loading states
- Empty states

Preserve all existing datasets, calculations, chart interactions and API integrations.

Avoid unnecessary gradients and 3D effects.

## Forms

Use consistent controls and labels.

Provide:

- Clear field labels
- Helpful descriptions
- Accessible validation messages
- Appropriate field spacing
- Visible focus states
- Disabled states
- Submission states
- Mobile-friendly interactions

Preserve existing form validation and submission logic.

## Citizen experience

Prioritize simplicity and accessibility.

Use larger touch targets.

Maintain language support.

Preserve all existing complaint submission, tracking, evidence upload and feedback workflows.

## PERMANENT PROTECTED VISUAL EXPERIENCES

These three visual experiences are **permanently frozen** and override any general redesign instructions in this skill:

1. **Public homepage before sign-in (`HaldenLandingPage.tsx` and its landing CSS/assets):** Never redesign layout, navigation, hero, typography, buttons, icons, illustrations, colors, gradients, animations (GSAP/Anime.js/Three.js), or responsive behavior.
2. **Officer Live Office 3D map (`AgenticCommandCenterPage.tsx`, `operations/*`, `CivicCity`, `cityEngine`, `cityModel`, `cityBuildings`, `NandedTalukaMap`, `CityMap2D`, `AgenticDigitalTwin3D`):** Never alter geometry, textures, lighting, shadows, camera, coordinates, agent positions/animations, zoom, or overlays. Only independent surrounding UI panels may be styled.
3. **Admin Live Office 2D agentic view (`PixelOfficeCanvas.tsx` and its canvas assets/rendering):** Never alter pixel artwork, layout, sprites, movement, replay rendering, or canvas dimensions. Only independent surrounding admin controls/inspectors may be styled.
4. **Indirect protection:** Do not alter these three experiences indirectly via global CSS resets, shared component defaults, Tailwind overrides, theme tokens, or container sizing.
5. **Restoration:** If any confirmed unintended redesign change touches a protected experience, restore only that regression from the trusted pre-redesign baseline without discarding unrelated work.

## Landing page (Protected)

The pre-sign-in public homepage (`HaldenLandingPage.tsx`) is **permanently protected** from redesign and must retain its original visual identity, typography, palette, artwork, animations, and interactions. Do not apply Vercel Geist restyling to it.

## Animations

Use subtle transitions.

Duration: 120-200ms for standard interactions.

Prefer opacity, background-color and small transforms.

Respect `prefers-reduced-motion`.

Reuse existing animation libraries only when needed.

Avoid unnecessary continuous animation.

## Accessibility

Preserve:

- Keyboard navigation
- Visible focus indicators
- Screen reader support
- Accessible labels
- Existing accessibility preferences
- Localization
- Sufficient contrast
- Responsive layouts
- Browser zoom compatibility

## Component states

Support relevant states:

- Default
- Hover
- Focus
- Active
- Selected
- Disabled
- Loading
- Empty
- Error
- Success
- Dark mode
- Mobile

## Engineering requirements

Preserve all existing APIs, component props, event handlers, callbacks, hooks, routes, authentication and business logic.

Update existing shared components before individual pages.

Reuse existing UI primitives whenever possible.

Avoid duplicated styling and unnecessary abstractions.

Do not modify backend files under any circumstances.

## Validation requirements

After future implementation phases, run:

- `pnpm typecheck`
- `pnpm lint`
- `pnpm test`
- `pnpm build`

Run applicable Playwright tests.

Inspect rendered pages when browser access is available.

Check desktop, tablet and mobile layouts.

Check light and dark themes.

Verify Git diff for frontend-only modifications.

Report unverified behavior honestly.
