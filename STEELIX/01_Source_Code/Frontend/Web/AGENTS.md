# LokSuno Frontend Agent Instructions

These instructions apply to the web frontend in `STEELIX/01_Source_Code/Frontend/Web/` and supplement the parent [AGENTS.md](../../Other_Files/hackfusion-grievance-platform/AGENTS.md). Follow both files for every frontend change.

## LokSuno Frontend Design Standards

1. For every frontend styling or UI/UX task, consult the `loksuno-geist` workspace skill at `.agents/skills/loksuno-geist/SKILL.md`.
2. Use the `web-design-guidelines` workspace skill at `.agents/skills/web-design-guidelines/SKILL.md` (and its bundled `references/command.md`) for design reviews and accessibility audits.
3. Follow Vercel Geist visual principles: minimalist, monochromatic, precise, high-contrast, whitespace-driven, and enterprise-grade. Avoid generic AI-generated UI aesthetics, excessive gradients, glassmorphism, rainbow charts, and emoji icons.
4. Use Geist typography: `Geist Variable` for primary UI text, `Geist Mono Variable` for IDs/timestamps/technical identifiers, and `Noto Sans Devanagari Variable` fallback for Marathi and Hindi content, with `tabular-nums` for analytics and counts.
5. Use Lucide React (`lucide-react`) as the standard icon library with consistent sizing and stroke widths (`1.5`–`2`). Verify icon exports against the installed version.
6. Use existing semantic `--ls-*` CSS variables and preserve the `staff`, `citizen`, and `graphite` theme identifiers. Do not introduce parallel or conflicting theme systems.
7. Use Recharts (`recharts`) for applicable chart implementations with restrained colors, thin axes, subtle grid lines, custom tooltips, accessible descriptions, and loading/empty states.
8. Preserve the existing React 19, TypeScript, Vite, Tailwind CSS v4, and `pnpm` stack. Do not migrate to Next.js or apply Next.js-only patterns.
9. Reuse and improve existing shared components in `src/components/ui/` before updating individual pages. Preserve existing component APIs, props, hooks, and callbacks.
10. Never modify backend code, database schema/migrations, Supabase configuration, environment variables, or secrets during UI redesign tasks.
11. Preserve API contracts, request/response structures, route guards, AI agent execution logic, grievance processing logic, and all business logic.
12. Preserve authentication, authorization, permissions, accessibility preferences, and localization/translation behavior (English, Hindi, Marathi).
13. Support both light (`staff` / `citizen`) and dark (`graphite`) themes with accessible foreground/background contrast and visible focus indicators.
14. Ensure responsive layouts across desktop, tablet, and mobile viewports, with generous touch targets for citizen-facing flows.
15. Run relevant validation checks after frontend changes: `pnpm typecheck`, `pnpm lint`, `pnpm test`, and `pnpm build` (plus applicable Playwright E2E checks).
