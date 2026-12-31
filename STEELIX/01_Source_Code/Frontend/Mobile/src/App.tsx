import React, { useCallback, useEffect, useState } from 'react'
import {
  FileText,
  Home,
  MessageSquare,
  Phone,
  PlusCircle,
  User,
} from 'lucide-react'
import { AuthScreen } from './components/AuthScreen'
import { CasesScreen } from './components/CasesScreen'
import { ProfileScreen } from './components/ProfileScreen'
import { ReportScreen } from './components/ReportScreen'
import { SahayakScreen } from './components/SahayakScreen'
import {
  fetchCategories,
  fetchJurisdictions,
  fetchMyGrievances,
  fetchPolicyFields,
  fetchProfile,
  type SahayakDraft,
} from './lib/api'
import { getStrings } from './lib/i18n'
import { getSupabase } from './lib/supabase'
import type {
  CategoryMasterItem,
  CitizenProfile,
  GrievanceFilterGroup,
  GrievanceListResponse,
  JurisdictionItem,
  LanguageCode,
  MobileTab,
  PolicyIntakeFieldItem,
} from './types'

export const App: React.FC = () => {
  const [locale, setLocale] = useState<LanguageCode>(() => {
    const saved = localStorage.getItem('loksuno.mobile.locale')
    return saved === 'hi' || saved === 'mr' ? saved : 'en'
  })
  const [tab, setTab] = useState<MobileTab>('home')
  const [signedIn, setSignedIn] = useState<boolean | null>(null)
  const [profile, setProfile] = useState<CitizenProfile | null>(null)
  const [categories, setCategories] = useState<CategoryMasterItem[]>([])
  const [jurisdictions, setJurisdictions] = useState<JurisdictionItem[]>([])
  const [policyFields, setPolicyFields] = useState<PolicyIntakeFieldItem[]>([])
  const [grievances, setGrievances] = useState<GrievanceListResponse | null>(null)
  const [filter, setFilter] = useState<GrievanceFilterGroup>('all')
  const [loadingList, setLoadingList] = useState(false)
  const [openCaseRef, setOpenCaseRef] = useState<string | null>(null)
  const [toast, setToast] = useState<string | null>(null)
  const [dataError, setDataError] = useState<string | null>(null)
  const [prefillDraft, setPrefillDraft] = useState<{
    draft: SahayakDraft
    gps?: { lat: number; lng: number; acc: number } | null
    nonce: number
  } | null>(null)

  const s = getStrings(locale)

  const handleLocale = (next: LanguageCode) => {
    setLocale(next)
    localStorage.setItem('loksuno.mobile.locale', next)
  }

  const showToast = (msg: string) => {
    setToast(msg)
    window.setTimeout(() => setToast(null), 3200)
  }

  const loadList = useCallback(async (nextFilter: GrievanceFilterGroup) => {
    setLoadingList(true)
    try {
      const res = await fetchMyGrievances(nextFilter)
      setGrievances(res)
    } catch {
      // keep existing state when offline
    } finally {
      setLoadingList(false)
    }
  }, [])

  const bootstrapCitizenData = useCallback(async () => {
    setDataError(null)
    try {
      const [prof, cats, jurs, pfields] = await Promise.all([
        fetchProfile(),
        fetchCategories(),
        fetchJurisdictions(),
        fetchPolicyFields().catch(() => [] as PolicyIntakeFieldItem[]),
      ])
      setProfile(prof)
      setCategories(cats)
      setJurisdictions(jurs)
      setPolicyFields(pfields)
      if (prof.preferred_language && !localStorage.getItem('loksuno.mobile.locale')) {
        handleLocale(prof.preferred_language)
      }
      await loadList('all')
    } catch (err) {
      setDataError(
        err instanceof Error
          ? `Could not load citizen data: ${err.message}`
          : 'Could not reach the backend server. Check the URL in Profile.',
      )
    }
  }, [loadList])

  useEffect(() => {
    const sb = getSupabase()
    if (!sb) {
      setSignedIn(false)
      return
    }
    void sb.auth.getSession().then(({ data }) => {
      const ok = Boolean(data.session)
      setSignedIn(ok)
      if (ok) void bootstrapCitizenData()
    })
    const { data: sub } = sb.auth.onAuthStateChange((_ev, session) => {
      const ok = Boolean(session)
      setSignedIn(ok)
      if (ok) void bootstrapCitizenData()
      else {
        setProfile(null)
        setGrievances(null)
      }
    })
    return () => sub.subscription.unsubscribe()
  }, [bootstrapCitizenData])

  const handleSignOut = async () => {
    const sb = getSupabase()
    if (sb) await sb.auth.signOut()
    setSignedIn(false)
    setTab('home')
  }

  if (signedIn === null) {
    return (
      <div className="flex min-h-screen items-center justify-center text-sm text-[var(--ls-muted)]">
        Loading LokSuno...
      </div>
    )
  }

  if (!signedIn) {
    return (
      <AuthScreen
        locale={locale}
        onChangeLocale={handleLocale}
        onSignedIn={() => {
          setSignedIn(true)
          void bootstrapCitizenData()
        }}
      />
    )
  }

  const counts = grievances?.counts ?? {
    total: 0,
    under_review: 0,
    in_progress: 0,
    resolved: 0,
    closed: 0,
  }

  const navItems: Array<{ id: MobileTab; label: string; icon: React.ReactNode }> = [
    { id: 'home', label: s.tabs.home, icon: <Home className="h-5 w-5" strokeWidth={1.5} /> },
    {
      id: 'report',
      label: s.tabs.report,
      icon: <PlusCircle className="h-5 w-5" strokeWidth={1.5} />,
    },
    { id: 'cases', label: s.tabs.cases, icon: <FileText className="h-5 w-5" strokeWidth={1.5} /> },
    {
      id: 'sahayak',
      label: s.tabs.sahayak,
      icon: <MessageSquare className="h-5 w-5" strokeWidth={1.5} />,
    },
    { id: 'profile', label: s.tabs.profile, icon: <User className="h-5 w-5" strokeWidth={1.5} /> },
  ]

  return (
    <div className="mx-auto flex min-h-screen max-w-md flex-col bg-[var(--ls-canvas)]">
      <header className="safe-top sticky top-0 z-20 flex min-h-14 items-center justify-between border-b border-[var(--ls-divider)] bg-[var(--ls-surface)] px-4 py-2">
        <div>
          <div className="text-sm font-semibold leading-none text-[var(--ls-ink)]">{s.brand}</div>
          <div className="mt-0.5 text-[11px] text-[var(--ls-muted)]">{s.subtitle}</div>
        </div>
        <select
          aria-label={s.language}
          value={locale}
          onChange={(e) => handleLocale(e.target.value as LanguageCode)}
          className="h-8 rounded-md border border-[var(--ls-divider)] bg-white px-2 text-xs text-[var(--ls-ink)]"
        >
          <option value="en">EN</option>
          <option value="hi">HI</option>
          <option value="mr">MR</option>
        </select>
      </header>

      {toast ? (
        <div
          role="status"
          className="mx-4 mt-3 rounded-lg border border-[var(--ls-success-border)] bg-[var(--ls-success-bg)] px-3 py-2 text-xs font-medium text-[var(--ls-success-fg)]"
        >
          {toast}
        </div>
      ) : null}

      {dataError ? (
        <div
          role="alert"
          className="mx-4 mt-3 flex items-center justify-between gap-2 rounded-lg border border-[var(--ls-danger-border)] bg-[var(--ls-danger-bg)] px-3 py-2 text-xs text-[var(--ls-danger-fg)]"
        >
          <span>{dataError}</span>
          <button
            type="button"
            onClick={() => void bootstrapCitizenData()}
            className="shrink-0 rounded border border-[var(--ls-danger-border)] bg-white px-2 py-1 font-medium text-[var(--ls-ink)]"
          >
            Retry
          </button>
        </div>
      ) : null}

      <main className="flex-1 px-4 pb-24 pt-4">
        {tab === 'home' ? (
          <div className="space-y-4">
            <section className="rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
              <p className="text-xs text-[var(--ls-muted)]">
                {profile?.display_name || profile?.email || 'Citizen'}
              </p>
              <h1 className="mt-1 text-lg font-semibold text-[var(--ls-ink)]">
                Your civic grievances
              </h1>
              <div className="mt-4 grid grid-cols-2 gap-3 tabular-nums">
                <div className="rounded-lg border border-[var(--ls-divider)] bg-white p-3">
                  <div className="text-[11px] text-[var(--ls-muted)]">Total filed</div>
                  <div className="mt-1 text-xl font-semibold text-[var(--ls-ink)]">
                    {counts.total ?? counts.all ?? 0}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--ls-divider)] bg-white p-3">
                  <div className="text-[11px] text-[var(--ls-muted)]">In progress</div>
                  <div className="mt-1 text-xl font-semibold text-[var(--ls-brand)]">
                    {counts.in_progress + counts.under_review}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--ls-divider)] bg-white p-3">
                  <div className="text-[11px] text-[var(--ls-muted)]">Resolved</div>
                  <div className="mt-1 text-xl font-semibold text-[var(--ls-success-fg)]">
                    {counts.resolved}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--ls-divider)] bg-white p-3">
                  <div className="text-[11px] text-[var(--ls-muted)]">Closed</div>
                  <div className="mt-1 text-xl font-semibold text-[var(--ls-muted)]">
                    {counts.closed}
                  </div>
                </div>
              </div>
            </section>

            <div className="grid grid-cols-2 gap-3">
              <button
                type="button"
                onClick={() => setTab('report')}
                className="min-h-12 rounded-xl bg-[var(--ls-brand)] px-4 text-sm font-medium text-white"
              >
                Report issue
              </button>
              <button
                type="button"
                onClick={() => setTab('sahayak')}
                className="min-h-12 rounded-xl border border-[var(--ls-divider)] bg-white px-4 text-sm font-medium text-[var(--ls-brand)]"
              >
                Ask Sahayak
              </button>
            </div>

            <section className="space-y-2 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 text-xs">
              <div className="flex items-center gap-2 font-medium text-[var(--ls-ink)]">
                <Phone className="h-4 w-4" strokeWidth={1.5} />
                {s.emergency}
              </div>
              <div className="grid grid-cols-2 gap-2 tabular-nums">
                <a
                  href="tel:112"
                  className="flex min-h-10 items-center justify-between rounded-lg border border-[var(--ls-divider)] bg-white px-3 font-medium"
                >
                  <span>Emergency</span>
                  <span className="font-mono text-[var(--ls-danger-fg)]">112</span>
                </a>
                <a
                  href="tel:108"
                  className="flex min-h-10 items-center justify-between rounded-lg border border-[var(--ls-divider)] bg-white px-3 font-medium"
                >
                  <span>Ambulance</span>
                  <span className="font-mono text-[var(--ls-brand)]">108</span>
                </a>
                <a
                  href="tel:181"
                  className="flex min-h-10 items-center justify-between rounded-lg border border-[var(--ls-divider)] bg-white px-3 font-medium"
                >
                  <span>Women</span>
                  <span className="font-mono text-[var(--ls-brand)]">181</span>
                </a>
                <a
                  href="tel:1098"
                  className="flex min-h-10 items-center justify-between rounded-lg border border-[var(--ls-divider)] bg-white px-3 font-medium"
                >
                  <span>Childline</span>
                  <span className="font-mono text-[var(--ls-brand)]">1098</span>
                </a>
              </div>
            </section>
          </div>
        ) : null}

        {tab === 'report' ? (
          <ReportScreen
            locale={locale}
            profile={profile}
            categories={categories}
            jurisdictions={jurisdictions}
            policyFields={policyFields}
            prefillDraft={prefillDraft}
            onRetryCatalog={() => void bootstrapCitizenData()}
            onGoToProfile={() => setTab('profile')}
            onCreated={(created) => {
              showToast(`Submitted ${created.tracking_ref}`)
              void loadList(filter)
              setOpenCaseRef(created.tracking_ref)
              setTab('cases')
            }}
            onQueuedOffline={() => {
              showToast('Saved offline. Will sync with Idempotency-Key.')
              setTab('profile')
            }}
          />
        ) : null}

        {tab === 'cases' ? (
          <CasesScreen
            locale={locale}
            list={grievances}
            filter={filter}
            loading={loadingList}
            initialOpenRef={openCaseRef}
            onClearInitialRef={() => setOpenCaseRef(null)}
            onFilterChange={(next) => {
              setFilter(next)
              void loadList(next)
            }}
            onRefresh={() => void loadList(filter)}
          />
        ) : null}

        {/* Keep Sahayak mounted so navigating between tabs never wipes or aborts chat */}
        <div className={tab === 'sahayak' ? '' : 'hidden'}>
          <SahayakScreen
            locale={locale}
            profile={profile}
            onApplyDraft={(draft, gps, openReportTab) => {
              setPrefillDraft({ draft, gps: gps ?? null, nonce: Date.now() })
              if (openReportTab) {
                setTab('report')
                showToast('Pre-filled grievance form from Sahayak.')
              }
            }}
            onOpenReport={() => setTab('report')}
          />
        </div>

        {tab === 'profile' ? (
          <ProfileScreen
            locale={locale}
            profile={profile}
            jurisdictions={jurisdictions}
            onChangeLocale={handleLocale}
            onProfileUpdated={setProfile}
            onBackendUrlChanged={() => void bootstrapCitizenData()}
            onSignOut={() => void handleSignOut()}
            onSyncedAny={() => {
              showToast('Offline queue synced.')
              void loadList(filter)
            }}
          />
        ) : null}
      </main>

      <nav
        aria-label="Citizen Portal navigation"
        className="safe-bottom fixed inset-x-0 bottom-0 z-30 mx-auto max-w-md border-t border-[var(--ls-divider)] bg-[var(--ls-surface)]"
      >
        <div className="grid grid-cols-5">
          {navItems.map((item) => {
            const active = tab === item.id
            return (
              <button
                key={item.id}
                type="button"
                aria-current={active ? 'page' : undefined}
                onClick={() => setTab(item.id)}
                className={`flex min-h-16 flex-col items-center justify-center gap-1 text-[11px] font-medium transition-colors ${
                  active ? 'text-[var(--ls-brand)]' : 'text-[var(--ls-muted)]'
                }`}
              >
                {item.icon}
                <span>{item.label}</span>
              </button>
            )
          })}
        </div>
      </nav>
    </div>
  )
}
