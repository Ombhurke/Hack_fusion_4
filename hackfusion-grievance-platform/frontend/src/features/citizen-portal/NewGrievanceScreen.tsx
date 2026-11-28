import React, { useMemo, useState } from 'react'
import { createGrievance, LokSunoApiError } from '../../services/loksunoApi'
import type {
  CategoryMasterItem,
  GrievanceDetail,
  JurisdictionItem,
} from '../../types/citizen'

interface NewGrievanceScreenProps {
  categories: CategoryMasterItem[]
  jurisdictions: JurisdictionItem[]
  catalogLoading: boolean
  catalogError: string | null
  onRetryCatalog: () => void
  onCreated: (created: GrievanceDetail) => void
  onCancel: () => void
}

export const NewGrievanceScreen: React.FC<NewGrievanceScreenProps> = ({
  categories,
  jurisdictions,
  catalogLoading,
  catalogError,
  onRetryCatalog,
  onCreated,
  onCancel,
}) => {
  const [title, setTitle] = useState('')
  const [selectedCategoryName, setSelectedCategoryName] = useState('')
  const [selectedCategoryId, setSelectedCategoryId] = useState('')
  const [description, setDescription] = useState('')
  const [jurisdictionId, setJurisdictionId] = useState('')
  const [locality, setLocality] = useState('')
  const [confirmedRouting, setConfirmedRouting] = useState(false)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)

  const distinctCategoryNames = useMemo(() => {
    const seen = new Set<string>()
    const list: string[] = []
    for (const item of categories) {
      if (!seen.has(item.category_name)) {
        seen.add(item.category_name)
        list.push(item.category_name)
      }
    }
    return list
  }, [categories])

  const filteredSubcategories = useMemo(() => {
    if (!selectedCategoryName) return []
    return categories.filter((c) => c.category_name === selectedCategoryName)
  }, [categories, selectedCategoryName])

  const selectedEntry = useMemo(
    () => categories.find((c) => c.category_id === selectedCategoryId) ?? null,
    [categories, selectedCategoryId],
  )

  const handleCategoryChange = (categoryName: string) => {
    setSelectedCategoryName(categoryName)
    setSelectedCategoryId('')
    setConfirmedRouting(false)
  }

  const handleSubcategoryChange = (categoryId: string) => {
    setSelectedCategoryId(categoryId)
    setConfirmedRouting(false)
  }

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (isSubmitting) return
    setErrorMessage(null)

    const cleanTitle = title.trim()
    const cleanDesc = description.trim()
    const cleanLocality = locality.trim()

    if (cleanTitle.length < 5) {
      setErrorMessage('Complaint title must be at least 5 characters.')
      return
    }
    if (!selectedEntry) {
      setErrorMessage('Please select a category and valid subcategory.')
      return
    }
    if (cleanDesc.length < 15) {
      setErrorMessage('Complaint description must be at least 15 characters.')
      return
    }
    if (!jurisdictionId) {
      setErrorMessage('Please select your taluka.')
      return
    }
    if (cleanLocality.length < 2) {
      setErrorMessage('Please enter your locality or area.')
      return
    }
    if (!confirmedRouting) {
      setErrorMessage(
        'Please confirm the selected category and derived responsible department before submitting.',
      )
      return
    }

    setIsSubmitting(true)
    try {
      const created = await createGrievance({
        title: cleanTitle,
        category_id: selectedEntry.category_id,
        subcategory: selectedEntry.subcategory,
        description: cleanDesc,
        jurisdiction_id: jurisdictionId,
        locality: cleanLocality,
      })
      onCreated(created)
    } catch (err) {
      setErrorMessage(
        err instanceof LokSunoApiError
          ? err.message
          : 'Unable to submit grievance right now. Please try again.',
      )
    } finally {
      setIsSubmitting(false)
    }
  }

  return (
    <section className="mx-auto max-w-2xl rounded-xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
      <div className="border-b border-slate-100 pb-4">
        <h1 className="text-xl font-semibold text-slate-900">Raise a new grievance</h1>
        <p className="mt-1 text-sm text-slate-600">
          Fill in the details below. Responsible department and SLA policy are derived
          automatically from the approved Category Master.
        </p>
      </div>

      {catalogLoading ? (
        <p className="py-8 text-sm text-slate-600">
          Loading approved categories and taluka list...
        </p>
      ) : catalogError ? (
        <div
          role="alert"
          className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-900"
        >
          <span>{catalogError}</span>
          <button
            type="button"
            onClick={onRetryCatalog}
            className="rounded border border-red-300 bg-white px-3 py-1 text-xs font-medium text-red-900"
          >
            Retry
          </button>
        </div>
      ) : (
        <form onSubmit={(e) => void handleSubmit(e)} className="mt-5 space-y-4" noValidate>
          {errorMessage ? (
            <p
              role="alert"
              className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900"
            >
              {errorMessage}
            </p>
          ) : null}

          <label className="block">
            <span className="text-sm font-medium text-slate-900">
              Complaint title <span className="text-red-700">*</span>
            </span>
            <input
              type="text"
              required
              maxLength={200}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Brief summary of the civic issue"
              className="mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
            />
          </label>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label className="block">
              <span className="text-sm font-medium text-slate-900">
                Category <span className="text-red-700">*</span>
              </span>
              <select
                required
                value={selectedCategoryName}
                onChange={(e) => handleCategoryChange(e.target.value)}
                className="mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
              >
                <option value="">Select category...</option>
                {distinctCategoryNames.map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </select>
            </label>

            <label className="block">
              <span className="text-sm font-medium text-slate-900">
                Subcategory <span className="text-red-700">*</span>
              </span>
              <select
                required
                disabled={!selectedCategoryName}
                value={selectedCategoryId}
                onChange={(e) => handleSubcategoryChange(e.target.value)}
                className="mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 disabled:bg-slate-50 disabled:text-slate-500 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
              >
                <option value="">Select subcategory...</option>
                {filteredSubcategories.map((item) => (
                  <option key={item.category_id} value={item.category_id}>
                    {item.subcategory}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {selectedEntry ? (
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-4 text-xs">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div>
                  <span className="block text-slate-500">Responsible department (read-only)</span>
                  <span className="mt-0.5 block font-medium text-slate-900">
                    {selectedEntry.responsible_department_name}
                  </span>
                </div>
                <div>
                  <span className="block text-slate-500">Default priority</span>
                  <span className="mt-0.5 block font-medium text-slate-900">
                    {selectedEntry.default_priority}
                  </span>
                </div>
                <div>
                  <span className="block text-slate-500">Target SLA</span>
                  <span className="mt-0.5 block font-medium text-slate-900">
                    {selectedEntry.sla_days} working days
                  </span>
                </div>
              </div>
              {selectedEntry.sensitive ? (
                <p className="mt-3 rounded border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-amber-950">
                  Confidential handling applies automatically to this category. Reporter identity
                  protection and human review rules cannot be disabled.
                </p>
              ) : null}
            </div>
          ) : null}

          <label className="block">
            <span className="text-sm font-medium text-slate-900">
              Complaint description <span className="text-red-700">*</span>
            </span>
            <textarea
              required
              rows={4}
              maxLength={5000}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Describe what happened, when it started, and nearby landmarks..."
              className="mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
            />
          </label>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label className="block">
              <span className="text-sm font-medium text-slate-900">
                Taluka <span className="text-red-700">*</span>
              </span>
              <select
                required
                value={jurisdictionId}
                onChange={(e) => setJurisdictionId(e.target.value)}
                className="mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
              >
                <option value="">Select taluka...</option>
                {jurisdictions.map((j) => (
                  <option key={j.id} value={j.id}>
                    {j.name}
                  </option>
                ))}
              </select>
            </label>

            <label className="block">
              <span className="text-sm font-medium text-slate-900">
                Locality / Area <span className="text-red-700">*</span>
              </span>
              <input
                type="text"
                required
                maxLength={200}
                value={locality}
                onChange={(e) => setLocality(e.target.value)}
                placeholder="Ward, colony, village, or area"
                className="mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
              />
            </label>
          </div>

          {selectedEntry ? (
            <label className="flex items-start gap-2.5 rounded-lg border border-slate-200 bg-slate-50 p-3.5 text-xs text-slate-800">
              <input
                type="checkbox"
                checked={confirmedRouting}
                onChange={(e) => setConfirmedRouting(e.target.checked)}
                className="mt-0.5 h-4 w-4 shrink-0 accent-blue-700"
              />
              <span>
                I confirm submitting this grievance under{' '}
                <strong>
                  {selectedEntry.category_name} — {selectedEntry.subcategory}
                </strong>{' '}
                for routing to <strong>{selectedEntry.responsible_department_name}</strong>.
              </span>
            </label>
          ) : null}

          <div className="flex flex-wrap items-center justify-end gap-3 pt-2">
            <button
              type="button"
              onClick={onCancel}
              className="rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isSubmitting}
              className="rounded-md bg-blue-700 px-5 py-2 text-sm font-medium text-white hover:bg-blue-800 disabled:opacity-50"
            >
              {isSubmitting ? 'Submitting grievance...' : 'Submit Grievance'}
            </button>
          </div>
        </form>
      )}
    </section>
  )
}
