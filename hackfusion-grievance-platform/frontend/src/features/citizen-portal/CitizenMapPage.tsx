import React, { useEffect, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { useLocale } from '../../i18n/localeContextState'
import { PortalLayout } from '../../layouts/PortalLayout'
import { signOutCitizenSession } from '../../services/authService'
import { fetchCategoryCatalog } from '../../services/loksunoApi'
import type { CategoryMasterItem } from '../../types/citizen'
import { navigateSpa } from '../ai-support/tourEngine'
import { RadiusSearchPanel } from '../location/RadiusSearchPanel'

const CitizenMapContent: React.FC = () => {
  const { t } = useLocale()
  const [categories, setCategories] = useState<CategoryMasterItem[]>([])

  useEffect(() => {
    let active = true
    void fetchCategoryCatalog()
      .then((rows) => {
        if (active) setCategories(rows)
      })
      .catch(() => {
        if (active) setCategories([])
      })
    return () => {
      active = false
    }
  }, [])

  return (
    <PortalLayout
      activeRoute="citizen_map"
      onSignOut={() => void signOutCitizenSession().finally(() => window.location.assign('/login'))}
    >
      <div className="space-y-4">
        <div className="border-b border-[var(--ls-divider)] pb-4">
          <h1 className="text-xl font-semibold tracking-tight text-[var(--ls-ink)] sm:text-2xl">
            {t('citizenMap.title')}
          </h1>
          <p className="mt-1 text-sm text-[var(--ls-muted)]">
            {'Explore your own GPS-confirmed grievances and verified spatial layers. Coordinates from other citizens and sensitive cases are never exposed.'}
          </p>
        </div>
        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 text-xs text-[var(--ls-muted)]">
          <p className="font-semibold text-[var(--ls-ink)]">{'Map Data & Privacy Notice'}</p>
          <p className="mt-1">
            {'Jurisdiction boundary polygons are shown only when verified geometries exist in the database (unavailable boundaries are never fabricated).'}
          </p>
        </div>
        <RadiusSearchPanel
          categories={categories}
          onOpenDetail={(refOrId) =>
            navigateSpa(`/portal/grievances/${encodeURIComponent(refOrId)}`)
          }
        />
      </div>
    </PortalLayout>
  )
}

export const CitizenMapPage: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <CitizenMapContent />
    </LocaleProvider>
  </AccessibilityProvider>
)
