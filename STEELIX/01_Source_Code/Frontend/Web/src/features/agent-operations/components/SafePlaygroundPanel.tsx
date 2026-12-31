import React, { useMemo, useRef, useState } from 'react'
import { runPlaygroundLiveTest, runPlaygroundPreview } from '../api'
import type { PlaygroundPreviewResponse } from '../types'

export interface PlaygroundDepartmentOption {
  code: string
  name: string
}

export interface SafePlaygroundPanelProps {
  departments?: PlaygroundDepartmentOption[]
  initialDepartmentCode?: string
  initialEmployeeName?: string
  initialInstructions?: string
  initialPermittedTools?: string[]
}

export const SafePlaygroundPanel: React.FC<SafePlaygroundPanelProps> = ({
  departments,
  initialDepartmentCode = '',
  initialEmployeeName = 'Department AI Employee',
  initialInstructions = '',
  initialPermittedTools,
}) => {
  const deptOptions = useMemo<PlaygroundDepartmentOption[]>(() => {
    if (departments && departments.length > 0) return departments
    if (initialDepartmentCode) {
      return [{ code: initialDepartmentCode, name: initialDepartmentCode }]
    }
    return []
  }, [departments, initialDepartmentCode])

  const [selectedDeptCode, setSelectedDeptCode] = useState(
    initialDepartmentCode || deptOptions[0]?.code || '',
  )
  const [personaOverride, setPersonaOverride] = useState<string | null>(null)
  const [language, setLanguage] = useState('en')
  const [complaint, setComplaint] = useState('')
  const [objective, setObjective] = useState('')
  const [running, setRunning] = useState(false)
  const [liveMode, setLiveMode] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<PlaygroundPreviewResponse | null>(null)
  const [resultConfigSig, setResultConfigSig] = useState<string | null>(null)
  const runSeqRef = useRef(0)

  const effectiveDeptCode = selectedDeptCode || initialDepartmentCode || deptOptions[0]?.code || ''
  const effectiveEmployeeName = personaOverride ?? initialEmployeeName
  const currentConfigSig = useMemo(
    () =>
      JSON.stringify({
        dept: effectiveDeptCode,
        name: effectiveEmployeeName,
        inst: initialInstructions,
        tools: [...(initialPermittedTools ?? [])].sort(),
        lang: language,
      }),
    [effectiveDeptCode, effectiveEmployeeName, initialInstructions, initialPermittedTools, language],
  )
  const isResultStale = result !== null && resultConfigSig !== currentConfigSig

  const handleRun = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!effectiveDeptCode) {
      setError('Select a configured department before running a test.')
      return
    }
    if (complaint.trim().length < 5) {
      setError('Enter a synthetic complaint of at least 5 characters.')
      return
    }
    const seq = ++runSeqRef.current
    const sigAtStart = currentConfigSig
    setRunning(true)
    setError(null)
    try {
      const payload = {
        department_code: effectiveDeptCode,
        employee_name: effectiveEmployeeName,
        synthetic_complaint: complaint.trim(),
        language,
        investigation_objective: objective.trim(),
        instructions: initialInstructions,
        permitted_tools: initialPermittedTools,
        require_approval_for_writes: true,
      }
      const preview = liveMode
        ? await runPlaygroundLiveTest(payload)
        : await runPlaygroundPreview(payload)
      if (runSeqRef.current !== seq) return
      setResult(preview)
      setResultConfigSig(sigAtStart)
    } catch (err) {
      if (runSeqRef.current !== seq) return
      setError(err instanceof Error ? err.message : 'Unable to run sandbox preview.')
    } finally {
      if (runSeqRef.current === seq) setRunning(false)
    }
  }

  return (
    <section className="space-y-4">
      <div className="rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-4 py-3 text-xs text-[var(--ls-state-warning-fg)]">
        Sandbox mode: test synthetic complaints before publishing. No real grievances, assignments,
        approvals, or citizen notifications are created.
      </div>

      <form
        onSubmit={handleRun}
        className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 space-y-4"
      >
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <label className="space-y-1 text-xs">
            <span className="font-medium text-[var(--ls-ink)]">Department</span>
            {deptOptions.length > 0 ? (
              <select
                value={effectiveDeptCode}
                onChange={(e) => setSelectedDeptCode(e.target.value)}
                className="w-full rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
              >
                {deptOptions.map((d) => (
                  <option key={d.code} value={d.code}>
                    {d.code} — {d.name}
                  </option>
                ))}
              </select>
            ) : (
              <input
                type="text"
                value={effectiveDeptCode}
                onChange={(e) => setSelectedDeptCode(e.target.value.toUpperCase())}
                placeholder="Enter department code (e.g. D002)"
                className="w-full rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
              />
            )}
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-[var(--ls-ink)]">Sandbox persona label</span>
            <input
              type="text"
              value={effectiveEmployeeName}
              onChange={(e) => setPersonaOverride(e.target.value)}
              className="w-full rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
            />
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-[var(--ls-ink)]">Language</span>
            <select
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
              className="w-full rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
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
            className="w-full rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-2 text-xs text-[var(--ls-ink)]"
          />
        </label>

        <label className="block space-y-1 text-xs">
          <span className="font-medium text-[var(--ls-ink)]">Investigation objective (optional)</span>
          <input
            type="text"
            value={objective}
            onChange={(e) => setObjective(e.target.value)}
            placeholder="Verify applicable SOPs and historical references."
            className="w-full rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
          />
        </label>

        {error ? <p className="text-xs text-[var(--ls-state-danger-fg)]">{error}</p> : null}

        <div className="flex flex-wrap items-center gap-3">
          <button
            type="submit"
            disabled={running}
            className="rounded-md border border-[var(--ls-brand)] bg-[var(--ls-brand)] px-3.5 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] disabled:opacity-60"
          >
            {running
              ? liveMode
                ? 'Running live sandbox test...'
                : 'Running preview...'
              : liveMode
                ? 'Run live model test'
                : 'Run sandbox preview'}
          </button>
          <label className="inline-flex items-center gap-1.5 text-xs text-[var(--ls-ink)]">
            <input
              type="checkbox"
              checked={liveMode}
              onChange={(e) => setLiveMode(e.target.checked)}
            />
            <span>Live model test (isolated, no writes)</span>
          </label>
        </div>
      </form>

      {result ? (
        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 space-y-3 text-xs">
          {isResultStale ? (
            <p className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-2.5 py-1 text-[11px] text-[var(--ls-state-warning-fg)]">
              Configuration changed since this result was generated. Re-run to verify the updated
              draft.
            </p>
          ) : null}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-semibold text-[var(--ls-ink)]">{result.label}</span>
            <span className="rounded border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-state-success-fg)]">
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
          {result.mode === 'live_model_sandbox' ? (
            <div className="space-y-1 border-t border-[var(--ls-border)] pt-2">
              <p className="font-medium text-[var(--ls-muted)]">
                Live model sandbox output ({result.model_name}
                {typeof result.duration_ms === 'number' ? ` · ${result.duration_ms}ms` : ''})
              </p>
              {result.provider_available && result.model_response ? (
                <p className="whitespace-pre-wrap text-[var(--ls-ink)] leading-relaxed">
                  {result.model_response}
                </p>
              ) : (
                <p className="text-[var(--ls-state-warning-fg)]">
                  {result.error_summary || 'Model provider unavailable.'}
                </p>
              )}
            </div>
          ) : null}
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
