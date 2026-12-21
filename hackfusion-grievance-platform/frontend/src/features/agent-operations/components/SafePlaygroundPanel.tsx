import React, { useState } from 'react'
import { runPlaygroundPreview } from '../api'
import type { PlaygroundPreviewResponse } from '../types'

const DEPARTMENTS = [
  { code: 'D001', name: 'Public Works Department' },
  { code: 'D002', name: 'Water Supply Department' },
  { code: 'D003', name: 'Sanitation Department' },
  { code: 'D004', name: 'Public Health Department' },
  { code: 'D005', name: 'Electricity Distribution Department' },
]

export const SafePlaygroundPanel: React.FC = () => {
  const [departmentCode, setDepartmentCode] = useState('D002')
  const [employeeName, setEmployeeName] = useState('Water Supply Assistant')
  const [language, setLanguage] = useState('en')
  const [complaint, setComplaint] = useState('')
  const [objective, setObjective] = useState('')
  const [running, setRunning] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<PlaygroundPreviewResponse | null>(null)

  const handleRun = async (e: React.FormEvent) => {
    e.preventDefault()
    if (complaint.trim().length < 5) {
      setError('Enter a synthetic complaint of at least 5 characters.')
      return
    }
    setRunning(true)
    setError(null)
    try {
      const preview = await runPlaygroundPreview({
        department_code: departmentCode,
        employee_name: employeeName,
        synthetic_complaint: complaint.trim(),
        language,
        investigation_objective: objective.trim(),
        require_approval_for_writes: true,
      })
      setResult(preview)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to run sandbox preview.')
    } finally {
      setRunning(false)
    }
  }

  return (
    <section className="space-y-4">
      <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900">
        Sandbox mode: test synthetic complaints before publishing. No real grievances, assignments,
        approvals, or citizen notifications are created.
      </div>

      <form
        onSubmit={handleRun}
        className="rounded-lg border border-[var(--ls-border)] bg-white p-4 space-y-4"
      >
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <label className="space-y-1 text-xs">
            <span className="font-medium text-[var(--ls-ink)]">Department</span>
            <select
              value={departmentCode}
              onChange={(e) => setDepartmentCode(e.target.value)}
              className="w-full rounded-md border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
            >
              {DEPARTMENTS.map((d) => (
                <option key={d.code} value={d.code}>
                  {d.code} — {d.name}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-[var(--ls-ink)]">Employee name</span>
            <input
              type="text"
              value={employeeName}
              onChange={(e) => setEmployeeName(e.target.value)}
              className="w-full rounded-md border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
            />
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-[var(--ls-ink)]">Language</span>
            <select
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
              className="w-full rounded-md border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
            >
              <option value="en">English</option>
              <option value="mr">Marathi</option>
              <option value="hi">Hindi</option>
            </select>
          </label>
        </div>

        <label className="block space-y-1 text-xs">
          <span className="font-medium text-[var(--ls-ink)]">Synthetic complaint</span>
          <textarea
            rows={3}
            value={complaint}
            onChange={(e) => setComplaint(e.target.value)}
            placeholder="Describe a non-personal test issue (e.g., recurring low water pressure near school)."
            className="w-full rounded-md border border-[var(--ls-border-strong)] bg-white px-2.5 py-2 text-xs text-[var(--ls-ink)]"
          />
        </label>

        <label className="block space-y-1 text-xs">
          <span className="font-medium text-[var(--ls-ink)]">Investigation objective (optional)</span>
          <input
            type="text"
            value={objective}
            onChange={(e) => setObjective(e.target.value)}
            placeholder="Verify applicable SOPs and historical references."
            className="w-full rounded-md border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
          />
        </label>

        {error ? <p className="text-xs text-rose-700">{error}</p> : null}

        <button
          type="submit"
          disabled={running}
          className="rounded-md border border-[var(--ls-brand)] bg-[var(--ls-brand)] px-3.5 py-1.5 text-xs font-medium text-white disabled:opacity-60"
        >
          {running ? 'Running preview...' : 'Run sandbox preview'}
        </button>
      </form>

      {result ? (
        <div className="rounded-lg border border-[var(--ls-border)] bg-white p-4 space-y-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-semibold text-[var(--ls-ink)]">{result.label}</span>
            <span className="rounded border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-900">
              {result.department_name}
            </span>
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <p className="font-medium text-[var(--ls-muted)]">Tool selection preview</p>
              <p className="text-[var(--ls-ink)]">{result.tool_selection_preview.join(', ')}</p>
            </div>
            <div className="space-y-1">
              <p className="font-medium text-[var(--ls-muted)]">Side effects blocked</p>
              <p className="text-[var(--ls-ink)]">{result.side_effects_blocked.join(', ')}</p>
            </div>
          </div>
          {result.historical_reference_preview.length > 0 ? (
            <div className="space-y-1 border-t border-[var(--ls-border)] pt-2">
              <p className="font-medium text-[var(--ls-muted)]">
                Advisory historical references (never authoritative policy)
              </p>
              <ul className="space-y-1">
                {result.historical_reference_preview.map((h) => (
                  <li key={h.grievance_id} className="tabular-nums text-[var(--ls-ink)]">
                    {h.grievance_id} · {h.category_id} · score {h.score} ({h.retrieval_mode})
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <p className="text-[var(--ls-muted)]">No matching non-sensitive historical references.</p>
          )}
        </div>
      ) : null}
    </section>
  )
}
