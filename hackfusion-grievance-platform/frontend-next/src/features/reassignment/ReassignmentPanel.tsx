'use client'
import React, { useId, useState } from 'react'
import { useLocale } from '../../i18n/localeContextState'
import { submitReassignment } from './api'
import type { ReassignGrievanceResponse } from './types'

export interface OfficerOption {
  userId: string
  label: string
}

export interface ReassignmentPanelProps {
  grievanceRefOrId: string
  officerOptions: OfficerOption[]
  onReassigned?: (result: ReassignGrievanceResponse) => void
}

export const ReassignmentPanel: React.FC<ReassignmentPanelProps> = ({
  grievanceRefOrId,
  officerOptions,
  onReassigned,
}) => {
  const { t } = useLocale()
  const officerIdField = useId()
  const reasonField = useId()
  const [newOfficerId, setNewOfficerId] = useState(officerOptions[0]?.userId ?? '')
  const [reason, setReason] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [successMsg, setSuccessMsg] = useState<string | null>(null)

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault()
    if (!newOfficerId || reason.trim().length < 5) {
      setErrorMsg(t('reassignment.reasonRequiredError'))
      return
    }
    setSubmitting(true)
    setErrorMsg(null)
    setSuccessMsg(null)
    try {
      const result = await submitReassignment(grievanceRefOrId, {
        new_officer_id: newOfficerId,
        reassignment_reason: reason.trim(),
      })
      setSuccessMsg(t('reassignment.successMessage', { ref: result.tracking_ref }))
      setReason('')
      onReassigned?.(result)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : t('reassignment.submitError'))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <section
      aria-labelledby="reassignment-panel-heading"
      className="rounded-lg border border-[var(--ls-border)] bg-white p-4 shadow-sm"
    >
      <h2 id="reassignment-panel-heading" className="text-lg font-semibold text-[var(--ls-ink)]">
        {t('reassignment.heading')}
      </h2>

      {errorMsg ? (
        <div role="alert" className="mt-3 rounded border border-red-300 bg-red-50 p-3 text-sm text-red-900">
          {errorMsg}
        </div>
      ) : null}

      {successMsg ? (
        <div
          role="status"
          className="mt-3 rounded border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-950"
        >
          {successMsg}
        </div>
      ) : null}

      <form onSubmit={handleSubmit} className="mt-3 space-y-3">
        <div>
          <label htmlFor={officerIdField} className="block text-sm font-medium text-[var(--ls-ink)]">
            {t('reassignment.targetOfficerLabel')}
          </label>
          <select
            id={officerIdField}
            value={newOfficerId}
            onChange={(event) => setNewOfficerId(event.target.value)}
            className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)]"
          >
            {officerOptions.map((opt) => (
              <option key={opt.userId} value={opt.userId}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor={reasonField} className="block text-sm font-medium text-[var(--ls-ink)]">
            {t('reassignment.reasonLabel')} *
          </label>
          <input
            id={reasonField}
            type="text"
            required
            minLength={5}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            placeholder={t('reassignment.reasonPlaceholder')}
            className="mt-1 w-full rounded-md border border-[var(--ls-border)] px-3 py-2 text-sm text-[var(--ls-ink)]"
          />
        </div>

        <button
          type="submit"
          disabled={submitting || !newOfficerId}
          className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-60"
        >
          {submitting ? t('reassignment.submitting') : t('reassignment.submitAction')}
        </button>
      </form>
    </section>
  )
}
