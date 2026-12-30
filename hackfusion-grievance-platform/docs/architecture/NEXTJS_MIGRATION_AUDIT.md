# LokSuno Next.js Migration Audit & Baseline

**Date:** 2026-12-31  
**Branch:** `next.js-conversion` (clean working tree at commit `57fb72e`)  
**Migration Mode:** Side-by-side non-destructive migration (`frontend/` preserved intact as fallback and comparison baseline; Next.js App Router app built in `frontend-next/`)

---

## 1. Existing Frontend Stack & Manifest (`frontend/package.json`)

| Item | Version / Value |
|---|---|
| Package manager | `pnpm@10.33.0` (`frontend/pnpm-lock.yaml`) |
| Node.js runtime | `v22.18.0` |
| Framework / bundler | `vite` `^8.3.8` (`@vitejs/plugin-react` `^6.3.0`) |
| React / React DOM | `react` `^19.3.1`, `react-dom` `^19.3.1` |
| TypeScript | `typescript` `^6.0.3` |
| Styling | `tailwindcss` `^4.3.5` + `@tailwindcss/vite` `^4.3.5` |
| Linting | `eslint` `^10.15.0`, `eslint-plugin-react-hooks` `^7.1.1`, `eslint-plugin-react-refresh` `^0.5.8`, `typescript-eslint` `^8.74.0` |
| Testing | `vitest` `^5.1.2`, `@testing-library/react` `^16.3.3`, `@testing-library/jest-dom` `^8.0.0`, `jsdom` `^31.0.1`, `axe-core` `^4.14.1`, `@playwright/test` `^1.65.1` |
| Auth / DB client | `@supabase/supabase-js` `^2.119.2` (PKCE, `detectSessionInUrl: false`, `persistSession: true`, `autoRefreshToken: true`) |
| Maps & Geospatial | `leaflet` `^1.9.4`, `react-leaflet` `^5.0.0`, `@geoman-io/leaflet-geoman-free` `^2.20.8` |
| 3D & Motion | `three` `^0.187.0`, `gsap` `^3.15.1`, `animejs` `5.1.0`, `lenis` `1.3.32`, `driver.js` `^1.14.0` |
| Deployment config | `frontend/vercel.json` (SPA rewrite `/(.*) -> /index.html`) |
| Launcher | `run_project.py` (Backend FastAPI `:8000`, Frontend Vite `:5173`, optional ngrok/cloudflared relays `:8010`/`:8011`) |
| Source inventory | **630** files in `frontend/src/` (374 `.tsx`, 224 `.ts`, 7 `.json`, 6 `.css`, 2 `.jpg`, 1 `.txt`, 16 `.gitkeep`), **138** test files in `frontend/src/` + 1 extension test file, **62** files in `frontend/public/` |

---

## 2. Complete Route Inventory (Discovered from `frontend/src/App.tsx`)

> Note: The older `docs/reports/frontend-complete-page-and-ui-inventory.md` listed 33 routes. Actual `frontend/src/App.tsx` defines the following complete route surface. No `/worker` route exists in the codebase; the field-worker / contractor portal lives at `/contractor` and `/contractor/respond`.

### Public, Support, Receipt & Extension Routes
| Path | Component | Notes / Query Params |
|---|---|---|
| `/` and `/home` | `HaldenLandingPage` | Also handles legacy `/?view=...`, `/?trackingRef=...`, `/?ref=...` (routes to `CitizenPortal`) and OAuth/recovery callbacks |
| `/services` | `ServicesDirectoryPage` | Searchable civic services catalog |
| `/services/[slug]` | `ServicesDirectoryPage` | Service detail + unknown-slug handling |
| `/track` | `PublicTrackPage` | Supports `?ref=...`, `?trackingRef=...`, `?token=...` |
| `/trace/[shareToken]` | `PublicTraceViewerPage` | Unauthenticated redacted public execution trace viewer |
| `/receipt` | `CitizenReceiptPage` | Signed completion receipt & YES/NO/Unsure + 1–5 rating (`?ref=...&token=...`) |
| `/help` | `HelpAndSupportPage` | FAQ search, Sahayak trigger, emergency 112 |
| `/policies/privacy` | `PrivacyPolicyPage` | Privacy & DPDP policy |
| `/policies/terms` | `TermsOfUsePage` | Terms of use |
| `/accessibility` | `AccessibilityStatementPage` | Accessibility statement |
| `/extension/connect` | `ExtensionConnectPage` | Browser extension short-lived token handoff |

### Authentication & Recovery Routes
| Path | Component | Notes / Query Params |
|---|---|---|
| `/login` | `CitizenLoginPage` | Supports `?returnTo=...` |
| `/register` | `CitizenRegisterPage` | Citizen registration |
| `/forgot-password` | `ForgotPasswordPage` | Password recovery request |
| `/reset-password` | `ForgotPasswordPage` | Recovery & invite password activation (`?type=invite`, `?type=recovery`) |
| `/auth/confirm` | `EmailConfirmPage` | Email verification confirmation |
| `/auth/callback` | `ForgotPasswordPage` / `CitizenPortal` | PKCE code / token_hash / recovery / invite callback |

### Contractor / Field-Worker Signed Portal
| Path | Component | Notes / Query Params |
|---|---|---|
| `/contractor`, `/contractor/respond`, `/contractor/[...slug]` | `ContractorPortalPage` | Signed link (`?assignment=...&token=...&step=verify#verify-work`); Accept/Reject/Start Work; raw-bytes BEFORE/AFTER photo upload preserving EXIF GPS & `capture="environment"` |

### Citizen Portal Routes (`CitizenRouteGuard` on standalone routes; self-guarded in `CitizenPortal`)
| Path | Component | Notes / Query Params |
|---|---|---|
| `/portal` | `CitizenPortal` | Supports `?view=dashboard|new_grievance|my_grievances|profile|assistant|citizen_map|map|citizen`, `?trackingRef=...`, `?ref=...` |
| `/portal/report` | `CitizenPortal` | New grievance form |
| `/portal/setup` | `CitizenPortal` | First-time citizen onboarding |
| `/portal/grievances` | `CitizenPortal` | List view or `?view=map` or `?trackingRef=...` |
| `/portal/grievances/[trackingRef]` | `CitizenPortal` | Grievance detail, timeline, comms, evidence, feedback/dispute |
| `/portal/settings` | `CitizenPortal` (`?section=profile`) or `CitizenRouteGuard` + `CitizenSettingsPage` | Supports `?section=profile|privacy|notifications|claim&token=...` |
| `/assistant`, `/portal/assistant` | `CitizenRouteGuard` + `CitizenAssistantPage` | AI Sahayak text mode |
| `/assistant/voice`, `/portal/assistant/voice` | `CitizenRouteGuard` + `CitizenAssistantPage` | AI Sahayak voice mode (`initialVoiceMode={true}`) |
| `/citizen/map`, `/portal/map` | `CitizenRouteGuard` + `CitizenMapPage` | Citizen grievance map |
| `/citizen/privacy`, `/citizen/settings` | `CitizenRouteGuard` + `CitizenSettingsPage` | Privacy, consent, email claim, WhatsApp preferences |

### Officer & Department Admin Portal Routes (All wrapped in `OfficerRouteGuard`)
| Path | Component | Notes / Query Params |
|---|---|---|
| `/officer` | `OfficerCommandCenterPage` | Also `?trackingRef=...`/`?ref=...` → `OfficerWorkQueuePage`; `?view=inbox`/`?tab=inbox` → `OfficerInboxPage` |
| `/officer/agentic` | `AgenticCommandCenterPage` | 3D civic city / operations intelligence |
| `/officer/inbox` | `OfficerInboxPage` | Triage/escalations/corrections inbox |
| `/officer/grievances` | `OfficerWorkQueuePage` | Queue (`?view=priority|sla`, `?trackingRef=...`) |
| `/officer/grievances/[trackingRef]` | `OfficerWorkQueuePage` | Case workspace |
| `/officer/ai`, `/officer/ai-capabilities` | `OfficerAiCapabilitiesPage` | AI assistant, mail, delegation, knowledge |
| `/officer/ai/operations` | `AdminStaffRouteGuard` + `AgentOperationsCenterPage` | Admin-only agent operations center |
| `/officer/escalations` | `OfficerInboxPage` | Initial section mapped from `?tab`/`?view` |
| `/officer/corrections` | `OfficerInboxPage` | `initialSection="corrections"` |
| `/officer/insights` | `OfficerAnalyticsHubPage` | Tab mapped from `?view`/`?tab` |
| `/officer/analytics` | `OfficerAnalyticsHubPage` | Tab mapped from `?view`/`?tab` |
| `/officer/map` | `OfficerAnalyticsHubPage` | `initialTab="map"` |
| `/officer/trends` | `OfficerAnalyticsHubPage` | `initialTab="trends"` |
| `/officer/scorecards` | `OfficerAnalyticsHubPage` | `initialTab="scorecards"` |
| `/officer/pivot` | `OfficerAnalyticsHubPage` | `initialTab="pivot"` |
| `/officer/performance` | `OfficerAnalyticsHubPage` | `initialTab="performance"` |
| `/officer/workload` | `OfficerAnalyticsHubPage` | `initialTab="workload"` |
| `/officer/audit` | `AuditComparisonPanel` | Before/after audit diff |
| `/officer/calendar` | `OfficerWorkloadCalendar` | Field visit scheduling calendar |
| `/officer/priority`, `/officer/sla` | `OfficerPriorityQueuePage` | Priority & SLA queue |
| `/officer/work-orders` | `WorkOrdersManagementPage` | Work orders & contractor discovery |
| `/officer/profile` | `OfficerProfileSettingsPage` | `mode="profile"` |
| `/officer/settings` | `OfficerProfileSettingsPage` | `mode` from `?section=profile` |

### Platform Admin Portal Routes
| Path | Component | Notes / Query Params |
|---|---|---|
| `/admin/login` | `AdminLoginPage` | Admin sign-in verified via `GET /api/v1/admin/me` |
| `/admin`, `/admin/operations` | `AdminOperationsPage` | Legacy `?view=permissions|access_p6|retention|retention_p8|holds|suppressions` → `AdminGovernancePage` |
| `/admin/live-office` | `AdminLiveOfficePage` | Pixel office workspace (`?dept=...`) |
| `/admin/executions` | `AdminExecutionExplorerPage` | Execution run explorer |
| `/admin/executions/[runId]` | `AdminExecutionExplorerPage` | Selected run detail |
| `/admin/departments` | `AdminDepartmentsPage` | Department directory |
| `/admin/departments/[departmentKey]` | `AdminAiEmployeesPage` | Department workspace (`?section`/`?tab`) |
| `/admin/departments/[departmentKey]/employee` | `AdminAiEmployeesPage` | `employeeStudioMode={true}` |
| `/admin/ai-employees` | `AdminAiEmployeesPage` | AI employee studio |
| `/admin/people` | `AdminPeoplePage` | People & access management |
| `/admin/people/[memberKey]` | `AdminPeoplePage` | Member detail |
| `/admin/governance` | `AdminGovernancePage` | Permissions, retention, holds, suppressions |
| `/admin/settings` | `AdminSettingsPage` | Admin settings |

### Not Found Fallback
- Any unmatched path renders `NotFoundPage` inside `PublicLayout`.

---

## 3. Environment Variable Audit (Keys Only — No Secret Values Recorded)

### Frontend Public Runtime Variables (migrated to `NEXT_PUBLIC_*`)
| Legacy Vite Variable | Next.js Variable | Usage |
|---|---|---|
| `VITE_API_BASE_URL` | `NEXT_PUBLIC_API_BASE_URL` | 31 frontend API modules; validated HTTPS + non-localhost in production |
| `VITE_SUPABASE_URL` | `NEXT_PUBLIC_SUPABASE_URL` | `src/lib/supabaseClient.ts` |
| `VITE_SUPABASE_PUBLISHABLE_KEY` | `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | `src/lib/supabaseClient.ts` |
| `VITE_EXTENSION_ID` | `NEXT_PUBLIC_EXTENSION_ID` | `src/features/browser-extension/ExtensionConnectPage.tsx` |
| `VITE_MAP_TILE_URL` | `NEXT_PUBLIC_MAP_TILE_URL` | `src/features/location/map-config.ts` |
| `VITE_MAP_TILE_ATTRIBUTION` | `NEXT_PUBLIC_MAP_TILE_ATTRIBUTION` | `src/features/location/map-config.ts` |

### Server-Only / Backend Variables (NEVER exposed to browser / NEVER prefixed with `NEXT_PUBLIC_`)
All remaining keys in repo-root `.env` (`DATABASE_URL`, `SUPABASE_MIGRATION_DATABASE_URL`, `SUPABASE_SECRET_KEY`, `LLM_API_KEY`, `SPEECH_API_KEY`, `LANGFUSE_*`, `LANGSMITH_*`, `ARIZE_*`, `GMAIL_OAUTH_*`, `META_WHATSAPP_*`, `RESEND_API_KEY`, `TWILIO_*`, `VOICE_ELEVENLABS_*`, `N8N_*`, `COMMUNICATIONS_*`, `LOKSUNO_BOOTSTRAP_ADMIN_*`, etc.) stay exclusively in the Python FastAPI backend environment.

### Backend CORS & Callback URLs
- `backend/app/core/config.py`: `_DEFAULT_CORS_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]`
- `frontend_base_url` / `public_app_base_url` / `contractor_portal_base_url` generate `/contractor/respond?assignment=...&token=...`, `/receipt?ref=...&token=...`, and `/track?ref=...&token=...` links.
- For side-by-side Next.js testing on port `3000` (or `5174`), `CORS_ORIGINS` in `.env` must include the Next.js origin (e.g., `http://localhost:3000,http://127.0.0.1:3000`).

---

## 4. Vite-Specific Patterns Requiring Next.js Adaptation

1. `import.meta.env.VITE_*` (34 source files) → centralized `src/lib/config/env.ts` using static `process.env.NEXT_PUBLIC_*` member expressions.
2. `import.meta.env.BASE_URL` (2 files: `cityEngine.ts`, `CivicCity.tsx`) → `'/'` helper.
3. `import.meta.env.DEV` (`App.tsx`) → `process.env.NODE_ENV !== 'production'`.
4. `import.meta.env.MODE === 'test'` (`translationService.ts`) → `process.env.NODE_ENV === 'test'`.
5. `import.meta.glob` (`src/i18n/hardcodedStrings.test.ts`) → test-only; continues working under Vitest.
6. Static PNG imports (`src/components/locationMapHelpers.ts` importing Leaflet marker icons) → unwrap Next.js `StaticImageData` (`typeof img === 'string' ? img : img.src`).
7. SPA navigation (`window.history.pushState` / `popstate` / internal `<a>` click interception) → registered Next.js App Router navigation bridge in `navigateSpa()` + `<AppProviders>`.
8. CSS imports: `leaflet/dist/leaflet.css`, `@geoman-io/leaflet-geoman-free/dist/leaflet-geoman.css`, `driver.js/dist/driver.css`, `src/index.css` (`@import "tailwindcss";` via `@tailwindcss/postcss`), plus route-level CSS (`landing.css`, `SignalLogin.css`).
9. Hydration safety: client-only browser checks (`canRunCity()`, `window.localStorage`, `window.location.search`) deferred to `useEffect` / client-only boundaries so SSR produces zero hydration mismatches.
10. Critical EXIF preservation: `ContractorPortalPage` + `contractorApi.ts` upload original `File` bytes via native `FormData` with NO `Content-Type` override, NO `next/image` optimization (`images: { unoptimized: true }`), NO canvas re-encoding.
11. Auth & PKCE callback preservation: `supabaseClient.ts` keeps `detectSessionInUrl: false` and `flowType: 'pkce'`; `/auth/callback`, `/auth/confirm`, `/forgot-password`, `/reset-password` preserve single deterministic exchange logic.
12. `sw.js`: Network-first navigation fallback updated to avoid assuming `/index.html` SPA rewrite when running on Next.js (keeps `/api/`, `/auth/`, Supabase, and `Authorization` excluded from cache).

---

## 5. Pre-Migration Baseline Verification Results (`frontend/`)

| Check | Command | Exit | Result |
|---|---|---:|---|
| Vite production build | `.\node_modules\.bin\vite build` | `0` | Built in 2.11s (`dist/` generated). 3 pre-existing `[INEFFECTIVE_DYNAMIC_IMPORT]` warnings (`PublicLayout.tsx`, `AuthPages.tsx`, `retention-policies/api.ts`) and chunk-size advisory (>500 kB). |
| TypeScript check | `.\node_modules\.bin\tsc -b --noEmit` | `2` | **2 pre-existing errors**: `src/features/officer-portal/OfficerReviewDecisionBar.tsx(484,20)` (`TS2367`) and `src/features/v4-portals/V4CoordinationPanel.tsx(91,27)` (`TS6133`). |
| ESLint | `.\node_modules\.bin\eslint .` | `1` | **40 pre-existing problems (35 errors, 5 warnings)** — primarily `react-hooks/set-state-in-effect`, `react-hooks/preserve-manual-memoization`, `react-hooks/purity`, plus `prefer-const` (`domTranslator.ts:120`), `no-control-regex` (`translationService.ts:278`), `no-useless-assignment` (`loksunoApi.ts:74`). |
| Vitest suite | `.\node_modules\.bin\vitest run` | `1` | **110 passed / 29 failed test files (566 passed / 55 failed tests, 2 uncaught errors, 621 total)** in 493.40s. Exact pre-existing failures are tracked so migration regressions are never confused with baseline failures. |

---

## 6. Safe Migration Strategy

1. **Preserve fallback:** Keep `frontend/` (original Vite SPA) completely untouched during migration and verification.
2. **Parallel Next.js workspace:** Build the complete Next.js App Router frontend in `frontend-next/` copying `src/`, `public/`, `scripts/`, and `tests/`.
3. **Controlled stages:**
   - Stage 1: Next.js config, Tailwind v4 PostCSS, TypeScript, ESLint, Vitest, `.env.example`.
   - Stage 2: Centralized `env.ts`, `supabaseClient`, `locationMapHelpers`, `cityEngine`/`CivicCity`, `navigateSpa` router bridge, `AppProviders`, root `layout.tsx`, `globals.css`, error/loading/not-found boundaries.
   - Stage 3: Public & Support App Router routes (`/`, `/home`, `/services`, `/services/[slug]`, `/track`, `/trace/[shareToken]`, `/help`, `/policies/*`, `/accessibility`, `/extension/connect`, `/receipt`).
   - Stage 4: Auth & Recovery App Router routes (`/login`, `/register`, `/forgot-password`, `/reset-password`, `/auth/confirm`, `/auth/callback`).
   - Stage 5: Contractor / Field-Worker signed portal (`/contractor`, `/contractor/respond`, `/contractor/[...slug]`).
   - Stage 6: Citizen portal App Router routes (`/portal`, `/portal/report`, `/portal/setup`, `/portal/grievances`, `/portal/grievances/[trackingRef]`, `/portal/settings`, `/assistant`, `/assistant/voice`, `/citizen/map`, `/citizen/privacy`, `/citizen/settings`).
   - Stage 7: Officer portal App Router routes (all `/officer/*` routes under `OfficerRouteGuard` layout).
   - Stage 8: Admin portal App Router routes (all `/admin/*` routes).
   - Stage 9: Typecheck, ESLint, Vitest, Next.js production build, Playwright side-by-side comparison vs Vite `:5173`.
   - Stage 10: Final report (`docs/architecture/NEXTJS_MIGRATION_REPORT.md`) + cutover & rollback instructions.
