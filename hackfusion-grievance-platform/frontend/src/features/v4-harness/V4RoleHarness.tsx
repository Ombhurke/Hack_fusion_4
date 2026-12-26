/**
 * Isolated B01 four-role harness for testing synthetic v4 scenarios across
 * citizen, officer, supervisor, and admin views at 360px and desktop widths.
 * Visually labels simulation mode; never auto-imported into production bundles.
 */

import { useState } from 'react'
import { deriveCaseDisplayState, formatUiStateBadge } from './adapters'
import { B01_SYNTHETIC_CASES, B01_VIRTUAL_CLOCK_START } from './fixtures'
import type {
  V4HarnessCaseFixture,
  V4RoleKey,
  V4UiLoadState,
  V4VirtualClockSnapshot,
} from './types'

export interface V4RoleHarnessProps {
  initialRole?: V4RoleKey
  cases?: readonly V4HarnessCaseFixture[]
  clock?: V4VirtualClockSnapshot
  forcedState?: V4UiLoadState | null
  accountKey?: string
}

const ROLE_TABS: readonly { key: V4RoleKey; label: string }[] = [
  { key: 'citizen', label: 'Citizen' },
  { key: 'officer', label: 'Officer' },
  { key: 'supervisor', label: 'Supervisor' },
  { key: 'admin', label: 'Admin' },
]

export function V4RoleHarness({
  initialRole = 'officer',
  cases = B01_SYNTHETIC_CASES,
  clock = B01_VIRTUAL_CLOCK_START,
  forcedState = null,
  accountKey = 'sim-account-1',
}: V4RoleHarnessProps) {
  const [role, setRole] = useState<V4RoleKey>(initialRole)
  const scopeKey = `${accountKey}:${role}`
  const [selection, setSelection] = useState<{ key: string; caseId: string | null }>({
    key: scopeKey,
    caseId: cases[0]?.id ?? null,
  })

  // Derive active case for current account/role scope so switching accounts never flashes stale data.
  const selectedCaseId =
    selection.key === scopeKey ? selection.caseId : (cases[0]?.id ?? null)
  const selectCase = (caseId: string) => setSelection({ key: scopeKey, caseId })

  const selectedCase = cases.find((c) => c.id === selectedCaseId) ?? null
  const effectiveState: V4UiLoadState =
    forcedState ??
    (cases.length === 0
      ? 'empty'
      : selectedCase
        ? deriveCaseDisplayState(selectedCase)
        : 'empty')

  return (
    <div
      className="mx-auto w-full max-w-5xl space-y-4 p-4 text-[var(--ls-ink,#14212b)]"
      data-testid="v4-role-harness"
      data-account-key={accountKey}
    >
      <div
        role="status"
        aria-live="polite"
        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-950"
      >
        <span className="font-semibold">
          SIMULATION HARNESS · Synthetic fixtures only (not live backend data)
        </span>
        <span className="font-mono text-[11px]">
          Virtual clock: {clock.nowIso} ({clock.timezone})
        </span>
      </div>

      <nav aria-label="Harness role switcher" className="flex flex-wrap gap-2">
        {ROLE_TABS.map((tab) => {
          const active = role === tab.key
          return (
            <button
              key={tab.key}
              type="button"
              aria-pressed={active}
              onClick={() => setRole(tab.key)}
              className={`rounded-lg border px-3 py-1.5 text-sm font-medium focus:outline-none focus:ring-2 focus:ring-[#24586D] ${
                active
                  ? 'border-[#24586D] bg-[#24586D] text-white'
                  : 'border-slate-300 bg-white text-slate-800 hover:bg-slate-50'
              }`}
            >
              {tab.label}
            </button>
          )
        })}
      </nav>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <section aria-label="Synthetic case list" className="space-y-2 md:col-span-1">
          <h2 className="text-sm font-semibold">Cases ({cases.length})</h2>
          {cases.length === 0 ? (
            <p className="rounded-lg border border-dashed border-slate-300 p-3 text-xs text-slate-600">
              No synthetic cases loaded.
            </p>
          ) : (
            <ul className="space-y-2">
              {cases.map((item) => {
                const isSelected = item.id === selectedCase?.id
                return (
                  <li key={item.id}>
                    <button
                      type="button"
                      aria-current={isSelected ? 'true' : undefined}
                      onClick={() => selectCase(item.id)}
                      className={`w-full rounded-lg border p-3 text-left text-xs focus:outline-none focus:ring-2 focus:ring-[#24586D] ${
                        isSelected
                          ? 'border-[#24586D] bg-[#F2F7F9]'
                          : 'border-slate-200 bg-white hover:border-slate-400'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono font-semibold">{item.trackingRef}</span>
                        <span className="text-[11px] text-slate-600">{item.departmentCode}</span>
                      </div>
                      <div className="mt-1 truncate font-medium">
                        {role === 'admin' && item.sensitive
                          ? 'Identity-protected case (redacted)'
                          : item.title}
                      </div>
                      <div className="mt-1 text-[11px] text-slate-600">{item.officialStatus}</div>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
        </section>

        <section
          aria-label="Selected case view"
          className="rounded-lg border border-slate-200 bg-white p-4 md:col-span-2"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2">
            <h2 className="text-sm font-semibold capitalize">{role} view</h2>
            <span
              data-testid="harness-ui-state"
              className="rounded border border-slate-300 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-700"
            >
              {formatUiStateBadge(effectiveState)}
            </span>
          </div>

          {forcedState === 'loading' ? (
            <p className="mt-4 text-sm text-slate-600">Loading case record…</p>
          ) : forcedState === 'forbidden' ? (
            <p role="alert" className="mt-4 text-sm text-red-700">
              You do not have permission to view this case under the current role scope.
            </p>
          ) : forcedState === 'failed' ? (
            <p role="alert" className="mt-4 text-sm text-red-700">
              Could not load the latest case packet. No action was committed.
            </p>
          ) : forcedState === 'stale' ? (
            <p role="alert" className="mt-4 text-sm text-amber-800">
              This packet is stale (epoch or revision changed). Refresh before acting.
            </p>
          ) : selectedCase ? (
            <dl className="mt-3 grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
              <div>
                <dt className="text-slate-500">Reference</dt>
                <dd className="font-mono font-semibold">{selectedCase.trackingRef}</dd>
              </div>
              <div>
                <dt className="text-slate-500">Official Status</dt>
                <dd className="font-medium">{selectedCase.officialStatus}</dd>
              </div>
              <div>
                <dt className="text-slate-500">Owner</dt>
                <dd>{selectedCase.ownerLabel ?? 'Unassigned'}</dd>
              </div>
              <div>
                <dt className="text-slate-500">Epoch / Revision</dt>
                <dd className="font-mono">
                  e{selectedCase.epoch} · r{selectedCase.revision}
                </dd>
              </div>
              <div className="sm:col-span-2">
                <dt className="text-slate-500">Blocker</dt>
                <dd className="font-medium text-amber-900">
                  {selectedCase.blockerLabel ?? 'None recorded'}
                </dd>
              </div>
              <div className="sm:col-span-2">
                <dt className="text-slate-500">Next permitted action</dt>
                <dd>{selectedCase.nextActionLabel}</dd>
              </div>
              {selectedCase.eligibleCohortCount ? (
                <div className="sm:col-span-2">
                  <dt className="text-slate-500">Citizen cohort snapshot (read-only)</dt>
                  <dd>
                    {selectedCase.participantOutcomes?.filter(
                      (p) => p.outcome !== 'timed_out' && p.outcome !== 'unreachable',
                    ).length ?? 0}
                    /{selectedCase.eligibleCohortCount} responded
                  </dd>
                </div>
              ) : null}
            </dl>
          ) : (
            <p className="mt-4 text-sm text-slate-600">Select a synthetic case to inspect.</p>
          )}
        </section>
      </div>
    </div>
  )
}
