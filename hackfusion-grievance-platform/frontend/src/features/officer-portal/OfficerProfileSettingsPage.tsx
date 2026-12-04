import React, { useEffect, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { AccessibilitySettingsPanel } from '../../components/AccessibilitySettingsPanel'
import { LanguageSelector } from '../../components/LanguageSelector'
import { ProfilePhotoUploader } from '../../components/ProfilePhotoUploader'
import { ErrorStateCard, LoadingStateCard } from '../../components/SystemStates'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { fetchOfficerContext } from '../officer-dashboard/api'
import type { OfficerContextResponse } from '../officer-dashboard/types'

interface OfficerWorkspacePrefs {
  defaultQueue: 'work_queue' | 'priority_queue'
  pageSize: 10 | 20 | 50
  density: 'comfortable' | 'compact'
  slaCountdownAlerts: boolean
  emailDigestEnabled: boolean
}

const PREFS_STORAGE_KEY_PREFIX = 'loksuno_officer_workspace_prefs_v2'

const DEFAULT_PREFS: OfficerWorkspacePrefs = {
  defaultQueue: 'work_queue',
  pageSize: 20,
  density: 'comfortable',
  slaCountdownAlerts: true,
  emailDigestEnabled: false,
}

function prefsStorageKey(userId?: string | null): string {
  return userId ? `${PREFS_STORAGE_KEY_PREFIX}:${userId}` : `${PREFS_STORAGE_KEY_PREFIX}:anon`
}

function loadPrefs(userId?: string | null): OfficerWorkspacePrefs {
  if (typeof window === 'undefined') return DEFAULT_PREFS
  try {
    const raw = window.localStorage.getItem(prefsStorageKey(userId))
    if (!raw) return DEFAULT_PREFS
    return { ...DEFAULT_PREFS, ...(JSON.parse(raw) as Partial<OfficerWorkspacePrefs>) }
  } catch {
    return DEFAULT_PREFS
  }
}

export const OfficerProfileSettingsPage: React.FC<{ mode?: 'profile' | 'settings' }> = ({
  mode = 'profile',
}) => {
  const [context, setContext] = useState<OfficerContextResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [errorCode, setErrorCode] = useState<401 | 403 | 500 | null>(null)
  const [prefs, setPrefs] = useState<OfficerWorkspacePrefs>(() => loadPrefs(null))
  const [savedNotice, setSavedNotice] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    fetchOfficerContext()
      .then((res) => {
        if (!active) return
        setContext(res)
        setPrefs(loadPrefs(res.user_id))
      })
      .catch((err) => {
        if (!active) return
        const status = err && typeof err === 'object' && 'status' in err ? Number(err.status) : 500
        if (status === 401) setErrorCode(401)
        else if (status === 403) setErrorCode(403)
        else setErrorCode(500)
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [])

  const updatePref = <K extends keyof OfficerWorkspacePrefs>(
    key: K,
    value: OfficerWorkspacePrefs[K],
  ) => {
    setPrefs((prev) => {
      const next = { ...prev, [key]: value }
      if (typeof window !== 'undefined') {
        window.localStorage.setItem(prefsStorageKey(context?.user_id), JSON.stringify(next))
      }
      return next
    })
    setSavedNotice('Device-local workspace display preference saved for this officer account.')
  }

  const isOnline = typeof navigator !== 'undefined' ? navigator.onLine : true

  return (
    <AccessibilityProvider>
      <LocaleProvider>
        <main id="main-content" className="min-h-screen bg-[#f5f5f5] px-4 py-8 sm:px-8 lg:px-12">
          <div className="mx-auto w-full max-w-7xl space-y-6">
            <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[var(--ls-border-strong)] pb-4">
              <div>
                <p className="text-[11px] font-bold uppercase tracking-wider text-[var(--ls-brand-800)]">
                  LOKSUNO / OFFICER
                </p>
                <h1 className="ls-serif mt-0.5 text-3xl font-bold text-[var(--ls-ink)]">
                  {mode === 'settings' ? 'Officer Settings' : 'Officer Profile'}
                </h1>
                <p className="mt-1 text-sm text-[var(--ls-muted)]">
                  Manage your queue preferences, SLA alerts, language, accessibility, and review active department assignments.
                </p>
              </div>
              <a
                href="/officer"
                className="inline-flex shrink-0 items-center gap-2 rounded-md border border-[#e5e5e5] bg-white px-4 py-2 text-sm font-medium text-[#14213d] shadow-2xs transition hover:border-[#fca311] hover:bg-[#fffbeb]"
              >
                <span aria-hidden="true">&larr;</span>
                <span>Back to Work Queue</span>
              </a>
            </div>

            {loading ? (
              <LoadingStateCard title="Loading officer profile" />
            ) : errorCode ? (
              <ErrorStateCard
                code={errorCode}
                primaryAction={{ label: 'Back to Officer Queue', href: '/officer' }}
              />
            ) : (
            <div className="space-y-6">
              {savedNotice && (
                <div
                  role="status"
                  className="flex items-center justify-between rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs font-medium text-emerald-900"
                >
                  <span>{savedNotice}</span>
                  <button
                    type="button"
                    onClick={() => setSavedNotice(null)}
                    className="text-[var(--ls-brand-800)] hover:underline"
                  >
                    Dismiss
                  </button>
                </div>
              )}

              <ProfilePhotoUploader
                initials={(context?.primary_role ?? 'OF').slice(0, 2).toUpperCase()}
                displayName={context?.primary_role ? `${context.primary_role} Officer` : 'Officer'}
                onPhotoUpdated={(msg) => setSavedNotice(msg)}
              />

              <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
                {/* 1. Active Staff Assignments & Live Workload */}
                <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 space-y-4">
                  <div className="flex items-center justify-between">
                    <h2 className="text-base font-bold text-[var(--ls-ink)]">
                      Active Staff Assignments
                    </h2>
                    <span className="rounded-full bg-[var(--ls-brand-50)] border border-[var(--ls-border)] px-2.5 py-0.5 text-xs font-semibold text-[var(--ls-brand-800)]">
                      {context?.primary_role?.toUpperCase() ?? 'OFFICER'}
                    </span>
                  </div>

                  {context && (
                    <div className="grid grid-cols-2 gap-3">
                      <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-canvas)] p-3">
                        <p className="text-xs text-[var(--ls-muted)]">Assigned open</p>
                        <p className="mt-0.5 text-xl font-bold tabular-nums text-[var(--ls-ink)]">
                          {context.assigned_open_count}
                        </p>
                      </div>
                      <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-canvas)] p-3">
                        <p className="text-xs text-[var(--ls-muted)]">Assigned overdue</p>
                        <p className="mt-0.5 text-xl font-bold tabular-nums text-[var(--ls-danger)]">
                          {context.assigned_overdue_count}
                        </p>
                      </div>
                    </div>
                  )}

                  {context && context.assignments.length > 0 ? (
                    <ul className="space-y-2.5">
                      {context.assignments.map((a) => (
                        <li
                          key={a.assignment_id}
                          className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-brand-50)] p-3.5 text-sm"
                        >
                          <p className="font-semibold text-[var(--ls-ink)]">{a.department_name}</p>
                          <p className="mt-0.5 text-xs text-[var(--ls-muted)]">
                            Role: <span className="font-medium uppercase">{a.role}</span> · Area:{' '}
                            {a.jurisdiction_name ?? 'Department-wide'}
                          </p>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-sm text-[var(--ls-muted)]">
                      No active staff assignments found.
                    </p>
                  )}
                </section>

                {/* 2. Work Queue & Display Preferences */}
                <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 space-y-4">
                  <h2 className="text-base font-bold text-[var(--ls-ink)]">
                    Queue &amp; Display Preferences
                  </h2>
                  <div className="space-y-4 text-sm">
                    <div className="flex items-center justify-between gap-4">
                      <div>
                        <label htmlFor="pref-default-queue" className="font-medium text-[var(--ls-ink)]">
                          Default Landing Queue
                        </label>
                        <p className="text-xs text-[var(--ls-muted)]">
                          Choose which queue opens first when you sign in.
                        </p>
                      </div>
                      <select
                        id="pref-default-queue"
                        value={prefs.defaultQueue}
                        onChange={(e) =>
                          updatePref(
                            'defaultQueue',
                            e.target.value as OfficerWorkspacePrefs['defaultQueue'],
                          )
                        }
                        className="rounded-lg border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs text-[var(--ls-ink)]"
                      >
                        <option value="work_queue">Work Queue</option>
                        <option value="priority_queue">Priority &amp; SLA Queue</option>
                      </select>
                    </div>

                    <div className="flex items-center justify-between gap-4">
                      <div>
                        <label htmlFor="pref-page-size" className="font-medium text-[var(--ls-ink)]">
                          Cases Per Page
                        </label>
                        <p className="text-xs text-[var(--ls-muted)]">
                          Number of grievance rows loaded per page.
                        </p>
                      </div>
                      <select
                        id="pref-page-size"
                        value={prefs.pageSize}
                        onChange={(e) =>
                          updatePref('pageSize', Number(e.target.value) as 10 | 20 | 50)
                        }
                        className="rounded-lg border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs text-[var(--ls-ink)]"
                      >
                        <option value={10}>10</option>
                        <option value={20}>20</option>
                        <option value={50}>50</option>
                      </select>
                    </div>

                    <div className="flex items-center justify-between gap-4">
                      <div>
                        <label htmlFor="pref-density" className="font-medium text-[var(--ls-ink)]">
                          Case Card Density
                        </label>
                        <p className="text-xs text-[var(--ls-muted)]">
                          Switch between comfortable spacing or compact triage lists.
                        </p>
                      </div>
                      <select
                        id="pref-density"
                        value={prefs.density}
                        onChange={(e) =>
                          updatePref('density', e.target.value as 'comfortable' | 'compact')
                        }
                        className="rounded-lg border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs text-[var(--ls-ink)]"
                      >
                        <option value="comfortable">Comfortable</option>
                        <option value="compact">Compact</option>
                      </select>
                    </div>
                  </div>
                </section>

                {/* 3. SLA & Notification Controls */}
                <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 space-y-4">
                  <h2 className="text-base font-bold text-[var(--ls-ink)]">
                    SLA Alerts &amp; Field Connectivity
                  </h2>
                  <div className="space-y-3 text-sm">
                    <label className="flex items-start justify-between gap-3 cursor-pointer">
                      <div>
                        <span className="font-medium text-[var(--ls-ink)]">
                          Highlight approaching SLA deadlines
                        </span>
                        <p className="text-xs text-[var(--ls-muted)]">
                          Show deadline warning badges in queue and calendar views.
                        </p>
                      </div>
                      <input
                        type="checkbox"
                        checked={prefs.slaCountdownAlerts}
                        onChange={(e) => updatePref('slaCountdownAlerts', e.target.checked)}
                        className="mt-1 h-4 w-4 accent-[var(--ls-brand-700)]"
                      />
                    </label>

                    <div className="flex items-start justify-between gap-3 rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] p-3">
                      <div>
                        <span className="font-medium text-[var(--ls-ink)]">
                          Department email digest
                        </span>
                        <p className="text-xs text-[var(--ls-muted)]">
                          Not enabled: scheduled officer SLA email digests require administrator outbox scheduling rather than device-local toggles.
                        </p>
                      </div>
                      <span className="rounded bg-neutral-200 px-2 py-0.5 text-[11px] font-medium text-neutral-700">
                        Unavailable
                      </span>
                    </div>

                    <div className="flex items-center justify-between border-t border-[var(--ls-border)] pt-3 text-xs">
                      <span className="text-[var(--ls-muted)]">Device Connectivity</span>
                      <span
                        className={`rounded-full px-2.5 py-0.5 font-semibold ${
                          isOnline
                            ? 'bg-emerald-50 text-[var(--ls-brand-800)]'
                            : 'bg-amber-50 text-amber-800'
                        }`}
                      >
                        {isOnline ? 'Online' : 'Offline Mode'}
                      </span>
                    </div>
                  </div>
                </section>

                {/* 4. Language & Accessibility */}
                <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 space-y-4">
                  <h2 className="text-base font-bold text-[var(--ls-ink)]">
                    Language &amp; Accessibility
                  </h2>
                  <div className="flex items-center justify-between border-b border-[var(--ls-border)] pb-4">
                    <span className="text-sm text-[var(--ls-muted)]">Interface Language</span>
                    <LanguageSelector />
                  </div>
                  <AccessibilitySettingsPanel />
                </section>
              </div>
            </div>
          )}
          </div>
        </main>
      </LocaleProvider>
    </AccessibilityProvider>
  )
}
