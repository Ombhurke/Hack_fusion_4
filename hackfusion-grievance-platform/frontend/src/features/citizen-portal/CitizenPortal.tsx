import { useCallback, useEffect, useState } from 'react'
import { CitizenAuthPanel } from '../../components/CitizenAuthPanel'
import { PortalLayout } from '../../layouts/PortalLayout'
import {
  processAuthCallbackAndRestoreSession,
  signOutCitizenSession,
  subscribeCitizenAuthState,
  type AuthActionError,
  type CitizenAuthSession,
} from '../../services/authService'
import {
  fetchCategoryCatalog,
  fetchGrievanceDetail,
  fetchJurisdictionCatalog,
  fetchMyGrievances,
  fetchMyProfile,
  LokSunoApiError,
} from '../../services/loksunoApi'
import type {
  CategoryMasterItem,
  CitizenProfile,
  GrievanceDetail,
  GrievanceFilterGroup,
  GrievanceListResponse,
  JurisdictionItem,
  PortalRoute,
} from '../../types/citizen'
import { DashboardScreen } from './DashboardScreen'
import { GrievanceDetailScreen } from './GrievanceDetailScreen'
import { MyGrievancesScreen } from './MyGrievancesScreen'
import { NewGrievanceScreen } from './NewGrievanceScreen'
import { ProfileScreen } from './ProfileScreen'

function detectAuthCallbackInWindow(): boolean {
  if (typeof window === 'undefined') return false
  return (
    window.location.pathname.endsWith('/auth/callback') ||
    window.location.search.includes('code=') ||
    window.location.search.includes('token_hash=') ||
    window.location.search.includes('error=') ||
    window.location.hash.includes('access_token=') ||
    window.location.hash.includes('error=')
  )
}

export function CitizenPortal() {
  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [isVerifyingCallback, setIsVerifyingCallback] = useState(() =>
    detectAuthCallbackInWindow(),
  )
  const [authCallbackError, setAuthCallbackError] = useState<AuthActionError | null>(null)

  const [route, setRoute] = useState<PortalRoute>('dashboard')
  const [profile, setProfile] = useState<CitizenProfile | null>(null)
  const [profileLoading, setProfileLoading] = useState(false)
  const [profileError, setProfileError] = useState<string | null>(null)

  const [grievanceFilter, setGrievanceFilter] = useState<GrievanceFilterGroup>('all')
  const [grievanceList, setGrievanceList] = useState<GrievanceListResponse | null>(null)
  const [listLoading, setListLoading] = useState(false)
  const [listError, setListError] = useState<string | null>(null)

  const [categories, setCategories] = useState<CategoryMasterItem[]>([])
  const [jurisdictions, setJurisdictions] = useState<JurisdictionItem[]>([])
  const [catalogLoading, setCatalogLoading] = useState(false)
  const [catalogError, setCatalogError] = useState<string | null>(null)

  const [selectedRef, setSelectedRef] = useState<string | null>(null)
  const [detail, setDetail] = useState<GrievanceDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [justSubmittedRef, setJustSubmittedRef] = useState<string | null>(null)

  const resetAuthenticatedData = useCallback(() => {
    setProfile(null)
    setProfileError(null)
    setGrievanceList(null)
    setListError(null)
    setCategories([])
    setJurisdictions([])
    setCatalogError(null)
    setSelectedRef(null)
    setDetail(null)
    setDetailError(null)
    setJustSubmittedRef(null)
    setRoute('dashboard')
  }, [])

  const handleApiFailure = useCallback(
    (err: unknown, fallbackMessage: string): string => {
      if (err instanceof LokSunoApiError) {
        if (err.status === 401) {
          void signOutCitizenSession().finally(() => {
            setAuthSession(null)
            resetAuthenticatedData()
          })
        }
        return err.message
      }
      return fallbackMessage
    },
    [resetAuthenticatedData],
  )

  const loadProfile = useCallback(async () => {
    setProfileLoading(true)
    setProfileError(null)
    try {
      const loaded = await fetchMyProfile()
      setProfile(loaded)
      document.documentElement.lang = loaded.preferred_language
    } catch (err) {
      setProfileError(
        handleApiFailure(err, 'Unable to load your citizen profile. Please retry.'),
      )
    } finally {
      setProfileLoading(false)
    }
  }, [handleApiFailure])

  const loadGrievances = useCallback(
    async (filterValue: GrievanceFilterGroup) => {
      setListLoading(true)
      setListError(null)
      try {
        const res = await fetchMyGrievances(filterValue)
        setGrievanceList(res)
      } catch (err) {
        setListError(
          handleApiFailure(err, 'Unable to load your grievances right now. Please retry.'),
        )
      } finally {
        setListLoading(false)
      }
    },
    [handleApiFailure],
  )

  const loadCatalogs = useCallback(async () => {
    setCatalogLoading(true)
    setCatalogError(null)
    try {
      const [cats, juris] = await Promise.all([
        fetchCategoryCatalog(),
        fetchJurisdictionCatalog(),
      ])
      setCategories(cats)
      setJurisdictions(juris)
    } catch (err) {
      setCatalogError(
        handleApiFailure(err, 'Unable to load category and taluka catalog. Please retry.'),
      )
    } finally {
      setCatalogLoading(false)
    }
  }, [handleApiFailure])

  const loadDetail = useCallback(
    async (refOrId: string) => {
      setDetailLoading(true)
      setDetailError(null)
      try {
        const loaded = await fetchGrievanceDetail(refOrId)
        setDetail(loaded)
      } catch (err) {
        setDetailError(
          handleApiFailure(err, 'Unable to load grievance details. Please retry.'),
        )
      } finally {
        setDetailLoading(false)
      }
    },
    [handleApiFailure],
  )

  useEffect(() => {
    let active = true
    const hasCallback = detectAuthCallbackInWindow()

    void processAuthCallbackAndRestoreSession().then((res) => {
      if (!active) return
      if (hasCallback) {
        setIsVerifyingCallback(false)
      }
      if (res.session) {
        setAuthSession(res.session)
      }
      if (res.callbackOutcome === 'signed_in' && res.session) {
        setAuthCallbackError(null)
        setRoute('dashboard')
      } else if (res.callbackOutcome === 'error' && res.error) {
        setAuthCallbackError(res.error)
      }
    })

    const unsubscribe = subscribeCitizenAuthState((nextSession) => {
      if (!active) return
      setAuthSession(nextSession)
      if (!nextSession) {
        resetAuthenticatedData()
      }
    })

    return () => {
      active = false
      unsubscribe()
    }
  }, [resetAuthenticatedData])

  useEffect(() => {
    if (!authSession?.isAuthenticated) return
    const timer = window.setTimeout(() => {
      void loadProfile()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [authSession?.isAuthenticated, authSession?.userId, loadProfile])

  useEffect(() => {
    if (!authSession?.isAuthenticated || !profile?.profile_complete) return
    const timer = window.setTimeout(() => {
      if (route === 'dashboard') {
        void loadGrievances('all')
      } else if (route === 'my_grievances') {
        void loadGrievances(grievanceFilter)
      } else if (route === 'new_grievance' && (categories.length === 0 || jurisdictions.length === 0)) {
        void loadCatalogs()
      }
    }, 0)
    return () => window.clearTimeout(timer)
  }, [
    authSession?.isAuthenticated,
    categories.length,
    grievanceFilter,
    jurisdictions.length,
    loadCatalogs,
    loadGrievances,
    profile?.profile_complete,
    route,
  ])

  const handleSignOut = async () => {
    await signOutCitizenSession()
    setAuthSession(null)
    setAuthCallbackError(null)
    resetAuthenticatedData()
  }

  const handleOpenDetail = (refOrId: string, submittedNow = false) => {
    setSelectedRef(refOrId)
    setJustSubmittedRef(submittedNow ? refOrId : null)
    setRoute('grievance_detail')
    void loadDetail(refOrId)
  }

  if (!authSession?.isAuthenticated) {
    return (
      <CitizenAuthPanel
        isVerifyingCallback={isVerifyingCallback}
        callbackError={authCallbackError}
        onClearAuthFeedback={() => setAuthCallbackError(null)}
      />
    )
  }

  if (profileLoading && !profile) {
    return (
      <PortalLayout
        activeRoute={route}
        showNavigation={false}
        onNavigate={setRoute}
        onSignOut={() => void handleSignOut()}
      >
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-sm text-slate-600 shadow-xs">
          Loading your LokSuno citizen account...
        </div>
      </PortalLayout>
    )
  }

  if (profileError && !profile) {
    return (
      <PortalLayout
        activeRoute={route}
        showNavigation={false}
        onNavigate={setRoute}
        onSignOut={() => void handleSignOut()}
      >
        <div
          role="alert"
          className="space-y-4 rounded-xl border border-red-200 bg-red-50 p-6 text-sm text-red-900"
        >
          <p>{profileError}</p>
          <button
            type="button"
            onClick={() => void loadProfile()}
            className="rounded-md border border-red-300 bg-white px-3.5 py-1.5 text-xs font-medium text-red-900"
          >
            Retry
          </button>
        </div>
      </PortalLayout>
    )
  }

  if (!profile) {
    return null
  }

  if (!profile.profile_complete) {
    return (
      <PortalLayout
        activeRoute="profile"
        showNavigation={false}
        onNavigate={setRoute}
        onSignOut={() => void handleSignOut()}
      >
        <ProfileScreen
          profile={profile}
          isFirstTimeSetup={true}
          onSaved={(updated) => {
            setProfile(updated)
            document.documentElement.lang = updated.preferred_language
            setRoute('dashboard')
          }}
        />
      </PortalLayout>
    )
  }

  const renderMain = () => {
    switch (route) {
      case 'dashboard':
        return (
          <DashboardScreen
            profile={profile}
            grievanceData={grievanceList}
            isLoading={listLoading}
            errorMessage={listError}
            onRetry={() => void loadGrievances('all')}
            onRaiseGrievance={() => {
              setJustSubmittedRef(null)
              setRoute('new_grievance')
            }}
            onViewAll={() => {
              setGrievanceFilter('all')
              setRoute('my_grievances')
            }}
            onOpenDetail={(refOrId) => handleOpenDetail(refOrId, false)}
          />
        )
      case 'new_grievance':
        return (
          <NewGrievanceScreen
            categories={categories}
            jurisdictions={jurisdictions}
            catalogLoading={catalogLoading}
            catalogError={catalogError}
            onRetryCatalog={() => void loadCatalogs()}
            onCreated={(created) => {
              setDetail(created)
              setSelectedRef(created.tracking_ref)
              setJustSubmittedRef(created.tracking_ref)
              setRoute('grievance_detail')
            }}
            onCancel={() => setRoute('dashboard')}
          />
        )
      case 'my_grievances':
        return (
          <MyGrievancesScreen
            data={grievanceList}
            activeFilter={grievanceFilter}
            isLoading={listLoading}
            errorMessage={listError}
            onChangeFilter={(filter) => setGrievanceFilter(filter)}
            onRetry={() => void loadGrievances(grievanceFilter)}
            onOpenDetail={(refOrId) => handleOpenDetail(refOrId, false)}
            onRaiseNew={() => {
              setJustSubmittedRef(null)
              setRoute('new_grievance')
            }}
          />
        )
      case 'grievance_detail':
        return (
          <GrievanceDetailScreen
            detail={detail}
            isLoading={detailLoading}
            errorMessage={detailError}
            justSubmitted={Boolean(justSubmittedRef && detail?.tracking_ref === justSubmittedRef)}
            onBack={() => {
              setJustSubmittedRef(null)
              setRoute('my_grievances')
            }}
            onRetry={() => {
              if (selectedRef) void loadDetail(selectedRef)
            }}
          />
        )
      case 'profile':
        return (
          <ProfileScreen
            profile={profile}
            isFirstTimeSetup={false}
            onSaved={(updated) => {
              setProfile(updated)
              document.documentElement.lang = updated.preferred_language
            }}
          />
        )
    }
  }

  return (
    <PortalLayout
      activeRoute={route}
      showNavigation={true}
      onNavigate={(nextRoute) => {
        setJustSubmittedRef(null)
        setRoute(nextRoute)
      }}
      onSignOut={() => void handleSignOut()}
    >
      {renderMain()}
    </PortalLayout>
  )
}
