import React, { useEffect, useState } from 'react'
import { type DepartmentReadinessReport, fetchDepartmentAiReadiness } from '../api'

export const DepartmentReadinessPanel: React.FC = () => {
  const [report, setReport] = useState<DepartmentReadinessReport | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      void fetchDepartmentAiReadiness(controller.signal)
        .then((res) => {
          if (!controller.signal.aborted) {
            setReport(res)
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

  if (loading) {
    return (
      <div className="rounded-lg border border-[var(--ls-border)] bg-white p-6 text-xs text-[var(--ls-muted)]">
        Loading official department AI readiness...
      </div>
    )
  }

  if (error || !report) {
    return (
      <div className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-xs text-amber-900">
        {error || 'Department readiness requires platform administrator access.'}
      </div>
    )
  }

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap gap-3 text-xs tabular-nums">
        <span className="rounded border border-[var(--ls-border)] bg-white px-3 py-1.5">
          Official departments: <strong>{report.total_official_departments}</strong>
        </span>
        <span className="rounded border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-emerald-900">
          Operational: <strong>{report.operational_count}</strong>
        </span>
        <span className="rounded border border-[var(--ls-border)] bg-white px-3 py-1.5 text-[var(--ls-muted)]">
          Unconfigured: <strong>{report.unconfigured_count}</strong>
        </span>
      </div>

      <div className="overflow-x-auto rounded-lg border border-[var(--ls-border)] bg-white">
        <table className="w-full text-left text-xs">
          <thead className="border-b border-[var(--ls-border)] bg-[var(--ls-canvas)] text-[var(--ls-muted)]">
            <tr>
              <th className="px-3 py-2 font-medium">Code</th>
              <th className="px-3 py-2 font-medium">Department</th>
              <th className="px-3 py-2 font-medium">Status</th>
              <th className="px-3 py-2 font-medium">Missing requirements</th>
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
                        ? 'border-emerald-200 bg-emerald-50 text-emerald-900'
                        : d.employee_configured
                          ? 'border-amber-200 bg-amber-50 text-amber-900'
                          : 'border-[var(--ls-border)] bg-[var(--ls-canvas)] text-[var(--ls-muted)]'
                    }`}
                  >
                    {d.operational
                      ? 'Operational'
                      : d.employee_configured
                        ? 'Needs publish'
                        : 'Unconfigured'}
                  </span>
                </td>
                <td className="px-3 py-2 text-[var(--ls-muted)]">
                  {d.missing_requirements.length > 0 ? d.missing_requirements.join(', ') : '—'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
