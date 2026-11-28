import React, { useMemo, useState } from 'react'
import {
  resolveCategoryLabel,
  resolveDepartmentLabel,
  resolveJurisdictionLabel,
  resolveSubcategoryLabel,
} from '../../i18n/controlledCatalog'
import { translatePriorityLevel } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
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
  const { t, tDynamic, nativeLanguage } = useLocale()
  const [title, setTitle] = useState('')
  const [selectedCategoryName, setSelectedCategoryName] = useState('')
  const [selectedCategoryId, setSelectedCategoryId] = useState('')
  const [description, setDescription] = useState('')
  const [jurisdictionId, setJurisdictionId] = useState('')
  const [locality, setLocality] = useState('')
  const [confirmedRouting, setConfirmedRouting] = useState(false)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)

  const distinctCategoryEntries = useMemo(() => {
    const seen = new Set<string>()
    const list: { rawName: string; displayName: string }[] = []
    for (const item of categories) {
      if (!seen.has(item.category_name)) {
        seen.add(item.category_name)
        list.push({
          rawName: item.category_name,
          displayName: resolveCategoryLabel(item.category_id, item.category_name, nativeLanguage),
        })
      }
    }
    return list
  }, [categories, nativeLanguage])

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
      setErrorMessage(t('newGrievance.validationTitleLength'))
      return
    }
    if (!selectedEntry) {
      setErrorMessage(t('newGrievance.validationCategory'))
      return
    }
    if (cleanDesc.length < 15) {
      setErrorMessage(t('newGrievance.validationDescriptionLength'))
      return
    }
    if (!jurisdictionId) {
      setErrorMessage(t('newGrievance.validationTaluka'))
      return
    }
    if (cleanLocality.length < 2) {
      setErrorMessage(t('newGrievance.validationLocality'))
      return
    }
    if (!confirmedRouting) {
      setErrorMessage(t('newGrievance.validationConfirm'))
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
          : t('newGrievance.submitError'),
      )
    } finally {
      setIsSubmitting(false)
    }
  }

  const renderConfirmRoutingLabel = (entry: CategoryMasterItem) => {
    const categoryDisplay = resolveCategoryLabel(
      entry.category_id,
      entry.category_name,
      nativeLanguage,
    )
    const subcategoryDisplay = resolveSubcategoryLabel(
      entry.category_id,
      entry.subcategory,
      nativeLanguage,
    )
    const departmentDisplay = resolveDepartmentLabel(
      entry.responsible_department_code,
      entry.responsible_department_name,
      nativeLanguage,
    )

    const template = t('newGrievance.confirmRoutingPrompt', {
      category: '__CATEGORY__',
      department: '__DEPARTMENT__',
    })
    const segments = template.split(/(__CATEGORY__|__DEPARTMENT__)/)
    return segments.map((part, idx) => {
      if (part === '__CATEGORY__') {
        return (
          <strong key={`cat-${idx}`} translate="no" className="notranslate">
            {categoryDisplay} — {subcategoryDisplay}
          </strong>
        )
      }
      if (part === '__DEPARTMENT__') {
        return (
          <strong key={`dept-${idx}`} translate="no" className="notranslate">
            {departmentDisplay}
          </strong>
        )
      }
      return <React.Fragment key={`txt-${idx}`}>{part}</React.Fragment>
    })
  }

  return (
    <section className="mx-auto max-w-2xl rounded-xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
      <div className="border-b border-slate-100 pb-4">
        <h1 className="text-xl font-semibold text-slate-900">{t('newGrievance.title')}</h1>
        <p className="mt-1 text-sm text-slate-600">{t('newGrievance.subtitle')}</p>
      </div>

      {catalogLoading ? (
        <p className="py-8 text-sm text-slate-600">{t('newGrievance.loadingCatalog')}</p>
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
            {t('common.retry')}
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
              {t('newGrievance.complaintTitleLabel')}{' '}
              <span className="text-red-700">{t('common.requiredMark')}</span>
            </span>
            <input
              type="text"
              translate="no"
              required
              maxLength={200}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder={t('newGrievance.complaintTitlePlaceholder')}
              className="notranslate mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
            />
          </label>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label className="block">
              <span className="text-sm font-medium text-slate-900">
                {t('newGrievance.categoryLabel')}{' '}
                <span className="text-red-700">{t('common.requiredMark')}</span>
              </span>
              <select
                required
                value={selectedCategoryName}
                onChange={(e) => handleCategoryChange(e.target.value)}
                className="mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
              >
                <option value="">{t('newGrievance.selectCategory')}</option>
                {distinctCategoryEntries.map((entry) => (
                  <option
                    key={entry.rawName}
                    value={entry.rawName}
                    translate="no"
                    className="notranslate"
                  >
                    {entry.displayName}
                  </option>
                ))}
              </select>
            </label>

            <label className="block">
              <span className="text-sm font-medium text-slate-900">
                {t('newGrievance.subcategoryLabel')}{' '}
                <span className="text-red-700">{t('common.requiredMark')}</span>
              </span>
              <select
                required
                disabled={!selectedCategoryName}
                value={selectedCategoryId}
                onChange={(e) => handleSubcategoryChange(e.target.value)}
                className="mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 disabled:bg-slate-50 disabled:text-slate-500 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
              >
                <option value="">{t('newGrievance.selectSubcategory')}</option>
                {filteredSubcategories.map((item) => (
                  <option
                    key={item.category_id}
                    value={item.category_id}
                    translate="no"
                    className="notranslate"
                  >
                    {resolveSubcategoryLabel(
                      item.category_id,
                      item.subcategory,
                      nativeLanguage,
                    )}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {selectedEntry ? (
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-4 text-xs">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div>
                  <span className="block text-slate-500">
                    {t('newGrievance.responsibleDepartment')}
                  </span>
                  <span
                    translate="no"
                    className="notranslate mt-0.5 block font-medium text-slate-900"
                  >
                    {resolveDepartmentLabel(
                      selectedEntry.responsible_department_code,
                      selectedEntry.responsible_department_name,
                      nativeLanguage,
                    )}
                  </span>
                </div>
                <div>
                  <span className="block text-slate-500">
                    {t('newGrievance.defaultPriority')}
                  </span>
                  <span className="mt-0.5 block font-medium text-slate-900">
                    {translatePriorityLevel(tDynamic, selectedEntry.default_priority)}
                  </span>
                </div>
                <div>
                  <span className="block text-slate-500">{t('newGrievance.targetSla')}</span>
                  <span className="mt-0.5 block font-medium text-slate-900">
                    {t('newGrievance.workingDays', { days: selectedEntry.sla_days })}
                  </span>
                </div>
              </div>
              {selectedEntry.sensitive ? (
                <p className="mt-3 rounded border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-amber-950">
                  {t('newGrievance.sensitiveNotice')}
                </p>
              ) : null}
            </div>
          ) : null}

          <label className="block">
            <span className="text-sm font-medium text-slate-900">
              {t('newGrievance.descriptionLabel')}{' '}
              <span className="text-red-700">{t('common.requiredMark')}</span>
            </span>
            <textarea
              translate="no"
              required
              rows={4}
              maxLength={5000}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder={t('newGrievance.descriptionPlaceholder')}
              className="notranslate mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
            />
          </label>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label className="block">
              <span className="text-sm font-medium text-slate-900">
                {t('newGrievance.talukaLabel')}{' '}
                <span className="text-red-700">{t('common.requiredMark')}</span>
              </span>
              <select
                required
                value={jurisdictionId}
                onChange={(e) => setJurisdictionId(e.target.value)}
                className="mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
              >
                <option value="">{t('newGrievance.selectTaluka')}</option>
                {jurisdictions.map((j) => (
                  <option
                    key={j.id}
                    value={j.id}
                    translate="no"
                    className="notranslate"
                  >
                    {resolveJurisdictionLabel(j, nativeLanguage)}
                  </option>
                ))}
              </select>
            </label>

            <label className="block">
              <span className="text-sm font-medium text-slate-900">
                {t('newGrievance.localityLabel')}{' '}
                <span className="text-red-700">{t('common.requiredMark')}</span>
              </span>
              <input
                type="text"
                translate="no"
                required
                maxLength={200}
                value={locality}
                onChange={(e) => setLocality(e.target.value)}
                placeholder={t('newGrievance.localityPlaceholder')}
                className="notranslate mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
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
              <span>{renderConfirmRoutingLabel(selectedEntry)}</span>
            </label>
          ) : null}

          <div className="flex flex-wrap items-center justify-end gap-3 pt-2">
            <button
              type="button"
              onClick={onCancel}
              className="rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              {t('common.cancel')}
            </button>
            <button
              type="submit"
              disabled={isSubmitting}
              className="rounded-md bg-blue-700 px-5 py-2 text-sm font-medium text-white hover:bg-blue-800 disabled:opacity-50"
            >
              {isSubmitting ? t('newGrievance.submitting') : t('newGrievance.submit')}
            </button>
          </div>
        </form>
      )}
    </section>
  )
}
