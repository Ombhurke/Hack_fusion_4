import React from 'react'
import { Select } from '../../../components/ui'
import { WORKFLOW_STATIONS } from '../agenticEventMapper'
import { NO_FILTERS, OPERATIONAL_LABELS, type CityFilters } from './cityModel'
import { humanize } from './format'
import type { CityCase } from './operationsApi'
import { SmallButton } from './parts'

const unique = (values: (string | undefined)[]) => [...new Set(values.filter((v): v is string => Boolean(v)))].sort().map((v): [string, string] => [v, v])

export const CityFiltersBar: React.FC<{ cases: CityCase[]; value: CityFilters; shown: number; onChange: (f: CityFilters) => void }> = ({ cases, value, shown, onChange }) => {
  const departments = [...new Map(cases.map((c) => [c.department_id, c.department_name]))].sort((a, b) => a[1].localeCompare(b[1]))
  const selects: [keyof CityFilters, string, [string, string][]][] = [
    ['taluka', 'talukas', unique(cases.map((c) => c.taluka ?? undefined))],
    ['department', 'departments', departments],
    ['category', 'categories', unique(cases.map((c) => c.category_name))],
    ['priority', 'priorities', ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'].map((p) => [p, humanize(p)])],
    ['stage', 'stages', WORKFLOW_STATIONS.map((s) => [s.id, s.label])],
    ['state', 'statuses', Object.entries(OPERATIONAL_LABELS)],
    ['contractor', 'contractors', unique(cases.map((c) => c.contractor?.name))],
  ]
  const active = Object.values(value).some(Boolean)
  return (
    <div role="group" aria-label="City filters" className="flex flex-wrap items-center gap-2">
      {selects.map(([key, name, options]) => (
        <div key={key} className="w-[calc(50%-0.25rem)] sm:w-40">
          <Select aria-label={`Filter by ${key === 'state' ? 'operational status' : key}`} value={value[key]} onChange={(e) => onChange({ ...value, [key]: e.target.value })}>
            <option value="">All {name}</option>
            {options.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </Select>
        </div>
      ))}
      {(['from', 'to'] as const).map((key) => (
        <label key={key} className="flex items-center gap-1.5 text-xs text-[var(--ls-muted)]">
          {key === 'from' ? 'Received from' : 'to'}
          <input type="date" value={value[key]} onChange={(e) => onChange({ ...value, [key]: e.target.value })} className="min-h-9 rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 text-[var(--ls-ink)]" />
        </label>
      ))}
      {active ? <SmallButton onClick={() => onChange(NO_FILTERS)}>Clear filters</SmallButton> : null}
      <span role="status" className="text-xs text-[var(--ls-muted)]">{shown} of {cases.length} shown</span>
    </div>
  )
}
