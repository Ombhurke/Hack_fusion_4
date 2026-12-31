import React, { useEffect, useId, useState } from 'react'
import { useLocale } from '../../i18n/localeContextState'
import { fetchCategoryCatalog, fetchJurisdictionCatalog } from '../../services/loksunoApi'
import type { CategoryMasterItem, JurisdictionItem } from '../../types/citizen'
import { prepareCaseDraft, submitCaseDraftExplicitly, updateCaseDraftField } from './api'
import type { CaseGrievanceDraftDTO } from './contracts'

export const ConversationalDraftStudio: React.FC = () => {
  const { t, nativeLanguage } = useLocale()
  const [message, setMessage] = useState('')
  const [draft, setDraft] = useState<CaseGrievanceDraftDTO | null>(null)
  const [editedTitle, setEditedTitle] = useState('')
  const [editedDescription, setEditedDescription] = useState('')
  const [categories, setCategories] = useState<CategoryMasterItem[]>([])
  const [jurisdictions, setJurisdictions] = useState<JurisdictionItem[]>([])
  const [selectedCategoryId, setSelectedCategoryId] = useState('')
  const [selectedJurisdictionId, setSelectedJurisdictionId] = useState('')
  const [locality, setLocality] = useState('')
  const [isLoading, setIsLoading] = useState(false)
  const [submittedRef, setSubmittedRef] = useState<string | null>(null)
  const [wasReplayed, setWasReplayed] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [lastFailedAction, setLastFailedAction] = useState<'prepare' | 'submit' | null>(null)

  const messageInputId = useId()
  const titleInputId = useId()
  const descriptionInputId = useId()
  const categorySelectId = useId()
  const jurisdictionSelectId = useId()
  const localityInputId = useId()
  const errorAlertId = useId()

  useEffect(() => {
    let active = true
    void Promise.all([
      fetchCategoryCatalog().catch(() => []),
      fetchJurisdictionCatalog().catch(() => []),
    ]).then(([cats, jurs]) => {
      if (!active) return
      setCategories(Array.isArray(cats) ? cats : [])
      setJurisdictions(Array.isArray(jurs) ? jurs : [])
    })
    return () => {
      active = false
    }
  }, [])

  const runPrepare = async () => {
    if (!message.trim()) return
    setIsLoading(true)
    setErrorMsg(null)
    setLastFailedAction(null)
    try {
      const prepared = await prepareCaseDraft({
        language_code: nativeLanguage,
        citizen_message: message.trim(),
      })
      setDraft(prepared)
      setEditedTitle(prepared.title)
      setEditedDescription(prepared.description)
      if (prepared.suggested_category_id) {
        setSelectedCategoryId(prepared.suggested_category_id)
      }
      const extractedLocality =
        prepared.location.broad_locality || prepared.location.address_text || ''
      if (extractedLocality && !locality.trim()) {
        setLocality(extractedLocality)
      }
      if (prepared.location.broad_taluka && jurisdictions.length > 0 && !selectedJurisdictionId) {
        const matchedJur = jurisdictions.find(
          (j) => j.name.toLowerCase() === prepared.location.broad_taluka?.toLowerCase(),
        )
        if (matchedJur) {
          setSelectedJurisdictionId(matchedJur.id)
        }
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err))
      setLastFailedAction('prepare')
    } finally {
      setIsLoading(false)
    }
  }

  const handlePrepare = async (e: React.FormEvent) => {
    e.preventDefault()
    await runPrepare()
  }

  const handleSaveTitleEdit = async () => {
    if (!draft) return
    setIsLoading(true)
    setErrorMsg(null)
    try {
      const updated = await updateCaseDraftField(draft.draft_id, 'title', 'edited', editedTitle)
      setDraft(updated)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err))
    } finally {
      setIsLoading(false)
    }
  }

  const handleSaveDescriptionEdit = async () => {
    if (!draft) return
    setIsLoading(true)
    setErrorMsg(null)
    try {
      const updated = await updateCaseDraftField(
        draft.draft_id,
        'description',
        'edited',
        editedDescription,
      )
      setDraft(updated)
      setEditedDescription(updated.description)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err))
    } finally {
      setIsLoading(false)
    }
  }

  const priorityBadgeClass = (priority: CaseGrievanceDraftDTO['suggested_priority']) => {
    if (priority === 'CRITICAL') return 'bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
    if (priority === 'HIGH') return 'bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]'
    if (priority === 'LOW') return 'bg-[var(--ls-surface-muted)] text-[var(--ls-ink-secondary)]'
    return 'bg-[var(--ls-state-info-bg)] text-[var(--ls-state-info-fg)]'
  }

  const handleExplicitSubmit = async () => {
    if (!draft) return
    setIsLoading(true)
    setErrorMsg(null)
    setLastFailedAction(null)
    try {
      const chosenCategory = categories.find(
        (c) => c.category_id === (selectedCategoryId || draft.suggested_category_id),
      )
      const res = await submitCaseDraftExplicitly(draft.draft_id, {
        category_id: selectedCategoryId || draft.suggested_category_id || undefined,
        subcategory: chosenCategory?.subcategory,
        jurisdiction_id: selectedJurisdictionId || undefined,
        locality: locality.trim() || undefined,
      })
      setSubmittedRef(res.grievance_reference)
      setWasReplayed(Boolean(res.replayed))
      setDraft({ ...draft, is_submitted: true })
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err))
      setLastFailedAction('submit')
    } finally {
      setIsLoading(false)
    }
  }

  return (
    <div className="space-y-5 rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 shadow-xs">
      <div className="border-b border-[var(--ls-divider)] pb-3">
        <h2 className="text-lg font-bold text-[var(--ls-heading)]">{t('aiCase.draftStudioTitle')}</h2>
        <p className="mt-1 text-xs text-[var(--ls-ink-secondary)]">{t('aiCase.draftStudioSubtitle')}</p>
      </div>

      {errorMsg && (
        <div
          id={errorAlertId}
          role="alert"
          aria-live="assertive"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3 text-xs text-[var(--ls-state-danger-fg)]"
        >
          <span>{errorMsg}</span>
          {lastFailedAction && (
            <button
              type="button"
              disabled={isLoading}
              onClick={() =>
                void (lastFailedAction === 'submit' ? handleExplicitSubmit() : runPrepare())
              }
              className="min-h-[44px] rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-3 py-2 text-xs font-semibold text-[var(--ls-state-danger-fg)] hover:bg-[var(--ls-state-danger-bg)] disabled:opacity-50"
            >
              Retry
            </button>
          )}
        </div>
      )}

      <form onSubmit={(e) => void handlePrepare(e)} className="space-y-3">
        <div>
          <label htmlFor={messageInputId} className="block text-xs font-medium text-[var(--ls-ink-secondary)]">
            {t('aiCase.describeIssueLabel')}
          </label>
          <textarea
            id={messageInputId}
            rows={3}
            value={message}
            aria-invalid={errorMsg ? 'true' : 'false'}
            aria-describedby={errorMsg ? errorAlertId : undefined}
            onChange={(e) => {
              setMessage(e.target.value)
              if (errorMsg) setErrorMsg(null)
            }}
            required
            className="mt-1 block w-full rounded-md border border-[var(--ls-border-strong)] p-2 text-sm"
          />
        </div>
        <button
          type="submit"
          disabled={isLoading || !message.trim()}
          className="min-h-[44px] rounded-md bg-emerald-700 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-800 disabled:opacity-50"
        >
          {isLoading ? t('aiCase.draftPreparing') : t('aiCase.prepareDraftButton')}
        </button>
      </form>

      {draft && (
        <div className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-semibold uppercase tracking-wide text-[var(--ls-ink-secondary)]">
              {t('aiCase.draftPreviewLabel')}
            </span>
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="rounded bg-[var(--ls-surface-muted)] px-2 py-0.5 text-[11px] font-medium uppercase text-[var(--ls-ink-secondary)]">
                {draft.language_code}
              </span>
              {draft.incident_duration && (
                <span className="rounded bg-[var(--ls-surface-muted)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-ink-secondary)]">
                  {draft.incident_duration}
                </span>
              )}
              <span
                className={`rounded px-2 py-0.5 text-xs font-medium ${priorityBadgeClass(draft.suggested_priority)}`}
              >
                {draft.suggested_priority}
              </span>
            </div>
          </div>

          <div>
            <label htmlFor={titleInputId} className="block text-xs font-medium text-[var(--ls-ink-secondary)]">
              {t('aiCase.draftTitleLabel')}
            </label>
            <div className="mt-1 flex gap-2">
              <input
                id={titleInputId}
                type="text"
                value={editedTitle}
                onChange={(e) => setEditedTitle(e.target.value)}
                className="flex-1 rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-sm"
              />
              <button
                type="button"
                onClick={() => void handleSaveTitleEdit()}
                className="rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-subtle)]"
              >
                {t('aiCase.saveEditButton')}
              </button>
            </div>
          </div>

          <div>
            <label htmlFor={descriptionInputId} className="block text-xs font-medium text-[var(--ls-ink-secondary)]">
              Description
            </label>
            <div className="mt-1 flex flex-col gap-2 sm:flex-row sm:items-start">
              <textarea
                id={descriptionInputId}
                rows={2}
                value={editedDescription}
                onChange={(e) => setEditedDescription(e.target.value)}
                className="flex-1 rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
              />
              <button
                type="button"
                onClick={() => void handleSaveDescriptionEdit()}
                className="rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-subtle)]"
              >
                Save Description
              </button>
            </div>
          </div>

          {draft.missing_info_prompts.length > 0 && (
            <ul className="list-disc pl-5 text-xs text-[var(--ls-state-warning-fg)]">
              {draft.missing_info_prompts.map((prompt) => (
                <li key={prompt}>{prompt}</li>
              ))}
            </ul>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            {categories.length > 0 && (
              <div>
                <label htmlFor={categorySelectId} className="block text-xs font-medium text-[var(--ls-ink-secondary)]">
                  Category
                </label>
                <select
                  id={categorySelectId}
                  value={selectedCategoryId}
                  onChange={(e) => setSelectedCategoryId(e.target.value)}
                  className="mt-1 block min-h-[44px] w-full rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-2 text-xs"
                >
                  <option value="">{draft.suggested_category_id || 'Select category'}</option>
                  {categories.map((cat) => (
                    <option key={cat.category_id} value={cat.category_id}>
                      {cat.category_name} — {cat.subcategory}
                    </option>
                  ))}
                </select>
              </div>
            )}
            {jurisdictions.length > 0 && (
              <div>
                <label htmlFor={jurisdictionSelectId} className="block text-xs font-medium text-[var(--ls-ink-secondary)]">
                  Taluka
                </label>
                <select
                  id={jurisdictionSelectId}
                  value={selectedJurisdictionId}
                  onChange={(e) => setSelectedJurisdictionId(e.target.value)}
                  className="mt-1 block min-h-[44px] w-full rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-2 text-xs"
                >
                  <option value="">Auto / department default</option>
                  {jurisdictions.map((j) => (
                    <option key={j.id} value={j.id}>
                      {j.name}
                    </option>
                  ))}
                </select>
              </div>
            )}
            <div>
              <label htmlFor={localityInputId} className="block text-xs font-medium text-[var(--ls-ink-secondary)]">
                Locality
              </label>
              <input
                id={localityInputId}
                type="text"
                value={locality}
                onChange={(e) => {
                  setLocality(e.target.value)
                  if (errorMsg) setErrorMsg(null)
                }}
                placeholder="Ward / landmark"
                className="mt-1 block min-h-[44px] w-full rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-2 text-xs"
              />
            </div>
          </div>

          {!submittedRef ? (
            <div className="space-y-1.5">
              <button
                type="button"
                disabled={isLoading || draft.is_submitted}
                onClick={() => void handleExplicitSubmit()}
                className="min-h-[44px] rounded-md bg-blue-700 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-800 disabled:opacity-50"
              >
                {t('aiCase.explicitConfirmSubmitButton')}
              </button>
              <p className="text-[11px] text-[var(--ls-muted)]">
                Drafts never create tickets until you click Confirm &amp; Submit.
              </p>
            </div>
          ) : (
            <div
              role="status"
              aria-live="polite"
              className="rounded-md border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] p-3 text-xs font-medium text-[var(--ls-state-success-fg)]"
            >
              {t('aiCase.submittedSuccess')}: <span className="font-mono">{submittedRef}</span>
              {wasReplayed ? ' (Idempotent replay — no duplicate ticket created)' : ''}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
