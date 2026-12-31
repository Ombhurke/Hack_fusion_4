import React, { useId } from 'react'
import { translateCanonicalStatus, translatePriorityLevel } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
import type { PriorityLevel } from '../../types/citizen'
import type {
  AssignmentFilterScope,
  OfficerQueueFilterOptions,
  OfficerWorkloadCalendarFilters,
} from '../../types/officer'

export interface CalendarFiltersProps {
  filters: OfficerWorkloadCalendarFilters
  filterOptions?: OfficerQueueFilterOptions
  onChangeFilter: <K extends keyof OfficerWorkloadCalendarFilters>(
    key: K,
    value: OfficerWorkloadCalendarFilters[K],
  ) => void
  onReset: () => void
}

export const CalendarFilters: React.FC<CalendarFiltersProps> = ({
  filters,
  filterOptions,
  onChangeFilter,
  onReset,
}) => {
  const { t, tDynamic } = useLocale()
  const baseId = useId()

  return (
    <section
      aria-label={t('officerCalendar.filtersHeading')}
      className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 shadow-xs"
    >
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-[1fr_1fr_1fr_auto]">
        <div>
          <label
            htmlFor={`${baseId}-priority`}
            className="block text-xs font-medium text-[var(--ls-ink)]"
          >
            {t('officerQueue.priorityLabel')}
          </label>
          <select
            id={`${baseId}-priority`}
            value={filters.priority ?? ''}
            onChange={(e) => onChangeFilter('priority', e.target.value as PriorityLevel | '')}
            className="mt-1 block w-full rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-sm text-[var(--ls-ink)]"
          >
            <option value="">{t('officerQueue.allPriorities')}</option>
            {(filterOptions?.priorities ?? ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW']).map((p) => (
              <option key={p} value={p}>
                {translatePriorityLevel(tDynamic, p)}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label
            htmlFor={`${baseId}-status`}
            className="block text-xs font-medium text-[var(--ls-ink)]"
          >
            {t('officerQueue.statusLabel')}
          </label>
          <select
            id={`${baseId}-status`}
            value={filters.status ?? ''}
            onChange={(e) => onChangeFilter('status', e.target.value)}
            className="mt-1 block w-full rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-sm text-[var(--ls-ink)]"
          >
            <option value="">{t('officerQueue.allStatuses')}</option>
            {(filterOptions?.statuses ?? []).map((st) => (
              <option key={st} value={st}>
                {translateCanonicalStatus(tDynamic, st, st)}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label
            htmlFor={`${baseId}-scope`}
            className="block text-xs font-medium text-[var(--ls-ink)]"
          >
            {t('officerQueue.assignmentLabel')}
          </label>
          <select
            id={`${baseId}-scope`}
            value={filters.assigned_scope ?? 'all'}
            onChange={(e) =>
              onChangeFilter('assigned_scope', e.target.value as AssignmentFilterScope)
            }
            className="mt-1 block w-full rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-sm text-[var(--ls-ink)]"
          >
            <option value="all">{t('officerQueue.assignmentAll')}</option>
            <option value="assigned_to_me">{t('officerQueue.assignmentMine')}</option>
            <option value="unassigned">{t('officerQueue.assignmentUnassigned')}</option>
          </select>
        </div>

        <div className="flex items-end">
          <button
            type="button"
            onClick={onReset}
            className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-focus-ring)]"
          >
            {t('officerQueue.resetFilters')}
          </button>
        </div>
      </div>
    </section>
  )
}
