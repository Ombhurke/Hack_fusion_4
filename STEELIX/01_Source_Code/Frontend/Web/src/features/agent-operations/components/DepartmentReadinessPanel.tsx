import React, { useEffect, useState } from 'react'
import {
  type DepartmentOnboardingTemplate,
  type DepartmentReadinessReport,
  fetchDepartmentAiReadiness,
  fetchDepartmentOnboardingTemplates,
} from '../api'

export const DepartmentReadinessPanel: React.FC = () => {
  const [report, setReport] = useState<DepartmentReadinessReport | null>(null)
  const [templates, setTemplates] = useState<DepartmentOnboardingTemplate[]>([])
  const [previewCode, setPreviewCode] = useState<string | null>(null)
  const [copiedCode, setCopiedCode] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      void Promise.all([
        fetchDepartmentAiReadiness(controller.signal),
        fetchDepartmentOnboardingTemplates(controller.signal).catch(() => null),
      ])
        .then(([res, tplRes]) => {
          if (!controller.signal.aborted) {
            setReport(res)
            if (tplRes) setTemplates(tplRes.templates)
            setError(null)
          }
        })
        .catch((err) => {
          if (!controller.signal.aborted) {
            setError(err instanceof Error ? err.message : 'Unable to load department readiness.')
          }
        })
        .finally(() => {
          if (!controller.signal.aborted) setLoading(false)
        })
    }, 0)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [])

  const selectedTemplate = previewCode
    ? templates.find((t) => t.department_code === previewCode) ?? null
    : null

  if (loading) {
    return (
      <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 text-xs text-[var(--ls-muted)]">
        Loading official department AI readiness...
      </div>
    )
  }

  if (error || !report) {
    return (
      <div className="rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-4 text-xs text-[var(--ls-state-warning-fg)]">
        {error || 'Department readiness requires platform administrator access.'}
      </div>
    )
  }

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap gap-3 text-xs tabular-nums">
        <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5">
          Official departments: <strong>{report.total_official_departments}</strong>
        </span>
        <span className="rounded border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-3 py-1.5 text-[var(--ls-state-success-fg)]">
          AI published: <strong>{report.operational_count}</strong>
          {typeof report.ai_scope_count === 'number' ? ` / ${report.ai_scope_count}` : ''}
        </span>
        {typeof report.human_operated_count === 'number' ? (
          <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-[var(--ls-muted)]">
            Standard Human Workflow: <strong>{report.human_operated_count}</strong>
          </span>
        ) : (
          <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-[var(--ls-muted)]">
            Unconfigured: <strong>{report.unconfigured_count}</strong>
          </span>
        )}
      </div>

      <div className="overflow-x-auto rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)]">
        <table className="w-full text-left text-xs">
          <thead className="border-b border-[var(--ls-border)] bg-[var(--ls-canvas)] text-[var(--ls-muted)]">
            <tr>
              <th className="px-3 py-2 font-medium">Code</th>
              <th className="px-3 py-2 font-medium">Department</th>
              <th className="px-3 py-2 font-medium">Status</th>
              <th className="px-3 py-2 font-medium">Access and setup</th>
              <th className="px-3 py-2 font-medium text-right">Onboarding</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--ls-border)]">
            {report.departments.map((d) => (
              <tr key={d.department_code}>
                <td className="px-3 py-2 font-mono font-medium text-[var(--ls-ink)]">
                  {d.department_code}
                </td>
                <td className="px-3 py-2 text-[var(--ls-ink)]">{d.department_name}</td>
                <td className="px-3 py-2">
                  <span
                    className={`rounded border px-2 py-0.5 text-[10px] font-medium ${
                      d.operational
                        ? 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
                        : d.employee_configured
                          ? 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]'
                          : 'border-[var(--ls-border)] bg-[var(--ls-canvas)] text-[var(--ls-muted)]'
                    }`}
                  >
                    {d.readiness_state === 'human_operated'
                      ? 'Human-operated'
                      : d.operational
                        ? 'AI published'
                        : d.employee_configured
                          ? 'AI Incomplete'
                          : 'AI Unavailable'}
                  </span>
                </td>
                <td className="px-3 py-2 text-[var(--ls-muted)]">
                  {(() => {
                    const details: string[] = [...d.missing_requirements]
                    if (d.employee_configured) {
                      if (d.scope_mode === 'selected_jurisdictions') {
                        details.push('Selected jurisdictions only')
                      } else if (d.scope_mode === 'department_all') {
                        details.push('All jurisdictions')
                      }
                      if (typeof d.permitted_tool_count === 'number') {
                        details.push(`${d.permitted_tool_count} permitted tools`)
                      }
                      if (d.case_lookup_permitted === false) {
                        details.push('Case lookup not permitted')
                      }
                      if (d.knowledge_lookup_permitted === false) {
                        details.push('Knowledge lookup not permitted')
                      }
                      if (d.indexed_source_count === 0) {
                        details.push('No indexed departmental guidance')
                      } else if (typeof d.indexed_source_count === 'number') {
                        details.push(
                          `${d.indexed_source_count} indexed source${d.indexed_source_count === 1 ? '' : 's'}`,
                        )
                      }
                    }
                    if (details.length === 0) return '—'
                    return (
                      <ul className="space-y-0.5">
                        {details.map((item) => (
                          <li key={item}>{item}</li>
                        ))}
                      </ul>
                    )
                  })()}
                </td>
                <td className="px-3 py-2 text-right">
                  {!d.employee_configured && templates.some((t) => t.department_code === d.department_code) ? (
                    <button
                      type="button"
                      onClick={() =>
                        setPreviewCode(previewCode === d.department_code ? null : d.department_code)
                      }
                      className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                    >
                      {previewCode === d.department_code ? 'Hide draft' : 'Preview draft'}
                    </button>
                  ) : (
                    <span className="text-[var(--ls-muted)]">—</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {selectedTemplate ? (
        <div className="space-y-2 rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] p-4 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h4 className="font-semibold text-[var(--ls-ink)]">
              Draft Onboarding Template · {selectedTemplate.department_code}{' '}
              {selectedTemplate.department_name}
            </h4>
            <div className="flex items-center gap-2">
              <span className="text-[11px] text-[var(--ls-muted)]">
                Preview only · Not saved or published automatically
              </span>
              <button
                type="button"
                onClick={() => {
                  if (navigator.clipboard) {
                    void navigator.clipboard.writeText(JSON.stringify(selectedTemplate, null, 2))
                  }
                  setCopiedCode(selectedTemplate.department_code)
                  window.setTimeout(() => setCopiedCode(null), 2000)
                }}
                className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
              >
                {copiedCode === selectedTemplate.department_code ? 'Copied' : 'Copy draft JSON'}
              </button>
            </div>
          </div>
          <p className="text-[var(--ls-ink)]">
            <strong>Purpose:</strong> {selectedTemplate.suggested_purpose}
          </p>
          <p className="text-[var(--ls-muted)]">
            <strong>Instructions:</strong> {selectedTemplate.suggested_instructions}
          </p>
          <div className="flex flex-wrap gap-3 text-[11px] text-[var(--ls-muted)]">
            <span>Read tools: {selectedTemplate.suggested_read_tools.join(', ')}</span>
            <span>Proposal tools: {selectedTemplate.suggested_proposal_tools.join(', ')}</span>
            <span>Languages: {selectedTemplate.supported_languages.join(', ')}</span>
            <span>Human approval required for writes: yes</span>
          </div>
        </div>
      ) : null}
    </section>
  )
}
