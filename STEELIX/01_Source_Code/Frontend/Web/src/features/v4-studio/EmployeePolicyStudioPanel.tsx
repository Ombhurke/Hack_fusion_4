/** B09b versioned four-department employee policy studio panel. */

import { useState } from 'react'

export type StudioDeptCode = 'D001' | 'D002' | 'D003' | 'D005'

export interface StudioPolicyPreset {
  departmentCode: StudioDeptCode
  departmentName: string
  rubricVersion: string
  photoRequired: boolean
  consultationDays: number
}

const PRESETS: Record<StudioDeptCode, StudioPolicyPreset> = {
  D001: {
    departmentCode: 'D001',
    departmentName: 'Public Works Department',
    rubricVersion: 'roads-rubric-v1.0.0',
    photoRequired: true,
    consultationDays: 7,
  },
  D002: {
    departmentCode: 'D002',
    departmentName: 'Water Supply Department',
    rubricVersion: 'water-rubric-v1.0.0',
    photoRequired: false,
    consultationDays: 7,
  },
  D003: {
    departmentCode: 'D003',
    departmentName: 'Sanitation Department',
    rubricVersion: 'sanitation-rubric-v1.0.0',
    photoRequired: true,
    consultationDays: 7,
  },
  D005: {
    departmentCode: 'D005',
    departmentName: 'Electricity Distribution Department',
    rubricVersion: 'electricity-rubric-v1.0.0',
    photoRequired: true,
    consultationDays: 7,
  },
}

const COMPATIBLE_MODELS = ['gemini-3.5-flash-lite', 'gemini-2.5-flash', 'gemini-2.5-pro'] as const

export interface EmployeePolicyStudioPanelProps {
  canPublish: boolean
  activeRevisionId?: string | null
  priorRevisionId?: string | null
  onValidate?: (draft: StudioPolicyPreset & { modelName: string }) => void
  onSimulate?: (draft: StudioPolicyPreset & { modelName: string }) => void
  onPublish?: (draft: StudioPolicyPreset & { modelName: string }) => void
  onRollback?: (targetRevisionId: string) => void
}

export function EmployeePolicyStudioPanel({
  canPublish,
  activeRevisionId = null,
  priorRevisionId = null,
  onValidate,
  onSimulate,
  onPublish,
  onRollback,
}: EmployeePolicyStudioPanelProps) {
  const [dept, setDept] = useState<StudioDeptCode>('D001')
  const [modelName, setModelName] = useState<string>(COMPATIBLE_MODELS[0])
  const [consultationDays, setConsultationDays] = useState<number>(PRESETS.D001.consultationDays)
  const [photoRequired, setPhotoRequired] = useState<boolean>(PRESETS.D001.photoRequired)
  const [statusMessage, setStatusMessage] = useState<string | null>(null)

  const selectDepartment = (next: StudioDeptCode) => {
    setDept(next)
    setConsultationDays(PRESETS[next].consultationDays)
    setPhotoRequired(PRESETS[next].photoRequired)
    setStatusMessage(null)
  }

  const currentDraft = {
    ...PRESETS[dept],
    consultationDays,
    photoRequired,
    modelName,
  }

  return (
    <section
      aria-label="Employee policy studio"
      className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 text-sm text-[var(--ls-heading)]"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-border)] pb-2">
        <div>
          <h3 className="text-sm font-medium text-[var(--ls-heading)]">Employee policy studio</h3>
          <p className="text-xs text-[var(--ls-muted)]">
            Four authorized departments · Sensitive auto-close stays blocked by backend policy
          </p>
        </div>
        {activeRevisionId ? (
          <span className="font-mono text-xs text-[var(--ls-ink-secondary)]">Active: {activeRevisionId}</span>
        ) : null}
      </header>

      <div className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-3">
        <label className="block space-y-1">
          <span className="font-medium text-[var(--ls-ink-secondary)]">Department preset</span>
          <select
            value={dept}
            onChange={(e) => selectDepartment(e.target.value as StudioDeptCode)}
            className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 focus:border-[var(--ls-brand)] focus:outline-none"
          >
            {(Object.keys(PRESETS) as StudioDeptCode[]).map((code) => (
              <option key={code} value={code}>
                {code} — {PRESETS[code].departmentName}
              </option>
            ))}
          </select>
        </label>

        <label className="block space-y-1">
          <span className="font-medium text-[var(--ls-ink-secondary)]">Compatible model</span>
          <select
            value={modelName}
            onChange={(e) => {
              setModelName(e.target.value)
              setStatusMessage(null)
            }}
            className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 focus:border-[var(--ls-brand)] focus:outline-none"
          >
            {COMPATIBLE_MODELS.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        </label>

        <label className="block space-y-1">
          <span className="font-medium text-[var(--ls-ink-secondary)]">Consultation window (days)</span>
          <input
            type="number"
            min={1}
            max={30}
            value={consultationDays}
            onChange={(e) => {
              setConsultationDays(Math.max(1, Math.min(30, Number(e.target.value) || 7)))
              setStatusMessage(null)
            }}
            className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 font-mono focus:border-[var(--ls-brand)] focus:outline-none"
          />
        </label>
      </div>

      <label className="flex items-center gap-2 text-xs text-[var(--ls-ink-secondary)]">
        <input
          type="checkbox"
          checked={photoRequired}
          onChange={(e) => {
            setPhotoRequired(e.target.checked)
            setStatusMessage(null)
          }}
        />
        Require photograph for completion proof (optional recommended for Water D002)
      </label>

      {statusMessage ? (
        <p role="status" className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-3 py-2 text-xs text-[var(--ls-ink-secondary)]">
          {statusMessage}
        </p>
      ) : null}

      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => {
            onValidate?.(currentDraft)
            setStatusMessage('Draft validation requested against server policy rules.')
          }}
          className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]"
        >
          Validate
        </button>
        <button
          type="button"
          onClick={() => {
            onSimulate?.(currentDraft)
            setStatusMessage('Simulation requested (no production state changed).')
          }}
          className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]"
        >
          Simulate
        </button>
        <button
          type="button"
          disabled={!canPublish}
          onClick={() => {
            onPublish?.(currentDraft)
            setStatusMessage('Publish submitted for authorized versioned revision.')
          }}
          className="rounded bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)] disabled:opacity-45"
        >
          Publish revision
        </button>
        {priorRevisionId && canPublish && onRollback ? (
          <button
            type="button"
            onClick={() => onRollback(priorRevisionId)}
            className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3 py-1.5 text-xs font-medium text-[var(--ls-state-warning-fg)] hover:bg-[var(--ls-state-warning-bg)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]"
          >
            Rollback to {priorRevisionId}
          </button>
        ) : null}
      </div>
    </section>
  )
}
