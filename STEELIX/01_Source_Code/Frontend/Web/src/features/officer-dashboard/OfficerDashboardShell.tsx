import React, { useEffect, useId, useState } from 'react'
import { ArrowRight } from 'lucide-react'
import { DEFAULT_ICON_STROKE } from '../../components/icons/iconSizes'
import { Button, InlineNotice, Input, Select } from '../../components/ui'
import { useLocale } from '../../i18n/localeContextState'
import { LokSunoApiError } from '../../services/loksunoApi'
import { fetchOfficerAssignedCases, fetchOfficerContext } from './api'
import type { OfficerCaseSummary, OfficerContextResponse } from './types'

export interface OfficerDashboardShellProps {
  onSelectCase?: (item: OfficerCaseSummary) => void
  children?: React.ReactNode
}

export const OfficerDashboardShell: React.FC<OfficerDashboardShellProps> = ({
  onSelectCase,
  children,
}) => {
  const { t, tDynamic, formatDateTime } = useLocale()
  const searchInputId = useId()
  const statusSelectId = useId()
  const [context, setContext] = useState<OfficerContextResponse | null>(null)
  const [cases, setCases] = useState<OfficerCaseSummary[]>([])
  const [statusFilter, setStatusFilter] = useState('')
  const [searchQuery, setSearchQuery] = useState('')
  const [loading, setLoading] = useState(true)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [forbidden, setForbidden] = useState(false)

  useEffect(() => {
    let cancelled = false
    Promise.all([
      fetchOfficerContext(),
      fetchOfficerAssignedCases({
        status: statusFilter || undefined,
        q: searchQuery || undefined,
      }),
    ])
      .then(([me, list]) => {
        if (cancelled) return
        setContext(me)
        setCases(list.items)
        setErrorMsg(null)
        setForbidden(false)
      })
      .catch((err) => {
        if (cancelled) return
        if (err instanceof LokSunoApiError && err.status === 403) {
          setForbidden(true)
          setErrorMsg(t('officerDashboard.forbiddenMessage'))
        } else {
          setForbidden(false)
          setErrorMsg(err instanceof Error ? err.message : t('officerDashboard.loadError'))
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [searchQuery, statusFilter, t])

  return (
    <section
      aria-labelledby="officer-dashboard-heading"
      className="mx-auto max-w-6xl space-y-6 p-4 md:p-6"
    >
      <header className="rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="text-xs font-medium text-[var(--ls-muted)]">
              {t('officerDashboard.workspaceEyebrow')}
            </p>
            <h1 id="officer-dashboard-heading" className="ls-page-title mt-0.5">
              {t('officerDashboard.title')}
            </h1>
            {context ? (
              <p className="mt-1 text-sm text-[var(--ls-ink-secondary)]">
                {context.display_name || context.email || context.user_id} —{' '}
                {tDynamic(`officerDashboard.role.${context.primary_role}`)}
              </p>
            ) : null}
          </div>

          {context ? (
            <dl className="flex flex-wrap gap-3" aria-label={t('officerDashboard.metricsLabel')}>
              <div className="rounded-[var(--ls-radius-button)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-4 py-2 text-right">
                <dt className="text-xs text-[var(--ls-muted)]">{t('officerDashboard.openAssignedCount')}</dt>
                <dd className="ls-kpi-value text-xl leading-7">{context.assigned_open_count}</dd>
              </div>
              <div className="rounded-[var(--ls-radius-button)] border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-4 py-2 text-right">
                <dt className="text-xs text-[var(--ls-state-warning-fg)]">
                  {t('officerDashboard.overdueAssignedCount')}
                </dt>
                <dd className="text-xl font-medium leading-7 ls-tabular text-[var(--ls-state-warning-fg)]">
                  {context.assigned_overdue_count}
                </dd>
              </div>
            </dl>
          ) : null}
        </div>

        {context && context.assignments.length > 0 ? (
          <ul
            aria-label={t('officerDashboard.scopeListLabel')}
            className="mt-4 flex flex-wrap gap-2"
          >
            {context.assignments.map((scope) => (
              <li
                key={scope.assignment_id}
                className="rounded-[var(--ls-radius-badge)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink-secondary)]"
              >
                {scope.department_name || t('officerDashboard.allDepartments')}
                {scope.jurisdiction_name ? ` • ${scope.jurisdiction_name}` : ''}
              </li>
            ))}
          </ul>
        ) : null}
      </header>

      {forbidden && errorMsg ? (
        <InlineNotice
          tone="danger"
          title={t('officerDashboard.forbiddenTitle')}
          description={errorMsg}
        />
      ) : null}

      {errorMsg && !forbidden ? (
        <InlineNotice tone="warning" description={errorMsg} />
      ) : null}

      <div className="rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5">
        <div className="mb-4 flex flex-wrap items-end gap-4">
          <div className="min-w-[220px] flex-1">
            <label htmlFor={searchInputId} className="mb-1.5 block text-sm font-medium text-[var(--ls-ink)]">
              {t('officerDashboard.searchLabel')}
            </label>
            <Input
              id={searchInputId}
              type="search"
              value={searchQuery}
              onChange={(event) => setSearchQuery(event.target.value)}
              placeholder={t('officerDashboard.searchPlaceholder')}
            />
          </div>

          <div className="min-w-[180px]">
            <label htmlFor={statusSelectId} className="mb-1.5 block text-sm font-medium text-[var(--ls-ink)]">
              {t('officerDashboard.statusFilterLabel')}
            </label>
            <Select
              id={statusSelectId}
              value={statusFilter}
              onChange={(event) => setStatusFilter(event.target.value)}
            >
              <option value="">{t('officerDashboard.allStatuses')}</option>
              <option value="ASSIGNED">{t('status.ASSIGNED')}</option>
              <option value="IN_PROGRESS">{t('status.IN_PROGRESS')}</option>
              <option value="NEEDS_CLARIFICATION">{t('status.NEEDS_CLARIFICATION')}</option>
              <option value="RESOLUTION_PENDING_REVIEW">
                {t('status.RESOLUTION_PENDING_REVIEW')}
              </option>
            </Select>
          </div>
        </div>

        {loading ? (
          <p className="text-sm text-[var(--ls-muted)]">{t('officerDashboard.loadingCases')}</p>
        ) : cases.length === 0 ? (
          <p className="text-sm text-[var(--ls-muted)]">{t('officerDashboard.emptyCases')}</p>
        ) : (
          <ul className="divide-y divide-[var(--ls-divider)]" aria-label={t('officerDashboard.casesListLabel')}>
            {cases.map((item) => (
              <li key={item.id} className="py-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="ls-mono text-xs font-medium text-[var(--ls-ink-secondary)]">{item.tracking_ref}</p>
                    <h2 className="text-sm font-medium text-[var(--ls-heading)]">{item.title}</h2>
                    <p className="text-xs text-[var(--ls-muted)]">
                      {item.category_name} • {item.taluka_name || item.locality}
                    </p>
                  </div>
                  <div className="flex items-center gap-3">
                    <span className="rounded-[var(--ls-radius-badge)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-xs font-medium text-[var(--ls-ink-secondary)]">
                      {item.status_label}
                    </span>
                    {item.sla_due_at ? (
                      <span className="text-xs ls-tabular text-[var(--ls-muted)]">
                        {t('officerDashboard.dueAtPrefix')} {formatDateTime(item.sla_due_at)}
                      </span>
                    ) : null}
                    {onSelectCase ? (
                      <Button
                        size="sm"
                        variant="primary"
                        trailingIcon={<ArrowRight size={13} strokeWidth={DEFAULT_ICON_STROKE} />}
                        onClick={() => onSelectCase(item)}
                      >
                        {t('officerDashboard.openCaseAction')}
                      </Button>
                    ) : null}
                  </div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>

      {children}
    </section>
  )
}
