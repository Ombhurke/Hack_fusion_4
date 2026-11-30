import React, { useEffect, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { AccessibilitySettingsPanel } from '../../components/AccessibilitySettingsPanel'
import { LanguageSelector } from '../../components/LanguageSelector'
import { ErrorStateCard, LoadingStateCard } from '../../components/SystemStates'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { signOutCitizenSession } from '../../services/authService'
import { fetchOfficerContext } from '../officer-dashboard/api'
import type { OfficerContextResponse } from '../officer-dashboard/types'
import { getOfficerNavItems } from './officerNav'

export const OfficerProfileSettingsPage: React.FC<{ mode?: 'profile' | 'settings' }> = ({
  mode = 'profile',
}) => {
  const [context, setContext] = useState<OfficerContextResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [errorCode, setErrorCode] = useState<401 | 403 | 500 | null>(null)

  useEffect(() => {
    let active = true
    fetchOfficerContext()
      .then((res) => {
        if (active) setContext(res)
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

  const activePath = mode === 'settings' ? '/officer/settings' : '/officer/profile'

  return (
    <AccessibilityProvider>
      <LocaleProvider>
        <WorkspaceShell
          workspaceLabel="OFFICER WORKSPACE"
          breadcrumb="LOKSUNO / OFFICER"
          title={mode === 'settings' ? 'Officer Settings' : 'Officer Profile'}
          subtitle="Review your active department and jurisdiction assignments, language, and accessibility preferences."
          navItems={getOfficerNavItems(activePath)}
          onSignOut={() => void signOutCitizenSession()}
          helpHref="/help"
        >
          {loading ? (
            <LoadingStateCard title="Loading officer profile" />
          ) : errorCode ? (
            <ErrorStateCard
              code={errorCode}
              primaryAction={{ label: 'Back to Officer Queue', href: '/officer' }}
            />
          ) : (
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
              <section className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 space-y-4">
                <h2 className="text-base font-bold text-[var(--ls-ink)]">
                  Active Staff Assignments
                </h2>
                {context && context.assignments.length > 0 ? (
                  <ul className="space-y-3">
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
                  <p className="text-sm text-[var(--ls-muted)]">No active staff assignments found.</p>
                )}
              </section>

              <section className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 space-y-4">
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
          )}
        </WorkspaceShell>
      </LocaleProvider>
    </AccessibilityProvider>
  )
}
