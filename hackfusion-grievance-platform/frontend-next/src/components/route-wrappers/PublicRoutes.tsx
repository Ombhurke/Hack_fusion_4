'use client'

import dynamic from 'next/dynamic'
import { useSearchParams } from 'next/navigation'
import { Suspense } from 'react'
import { RouteLoadingFallback } from '@/components/next/RouteLoadingFallback'
import { navigateSpa } from '@/features/ai-support/tourEngine'
import { HaldenLandingPage } from '@/features/public/HaldenLandingPage'
import {
  AccessibilityStatementPage,
  HelpAndSupportPage,
  PrivacyPolicyPage,
  TermsOfUsePage,
} from '@/features/public/PolicyAndSupportPages'
import { ServicesDirectoryPage } from '@/features/public/ServicesDirectoryPage'
import {
  CITIZEN_LEGACY_VIEW_KEYS,
  isAuthCallbackLocation,
  isRecoveryOrInviteCallbackLocation,
} from '@/routes/routeRegistry'

const CitizenPortal = dynamic(
  () => import('@/features/citizen-portal/CitizenPortal').then((m) => ({ default: m.CitizenPortal })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const ForgotPasswordPage = dynamic(
  () => import('@/features/public/AuthPages').then((m) => ({ default: m.ForgotPasswordPage })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const PublicTrackPage = dynamic(
  () => import('@/features/public/PublicTrackPage').then((m) => ({ default: m.PublicTrackPage })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const PublicTraceViewerPage = dynamic(
  () =>
    import('@/features/agent-operations/PublicTraceViewerPage').then((m) => ({
      default: m.PublicTraceViewerPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const ExtensionConnectPage = dynamic(
  () =>
    import('@/features/browser-extension/ExtensionConnectPage').then((m) => ({
      default: m.ExtensionConnectPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const CitizenReceiptPage = dynamic(
  () =>
    import('@/features/citizen-portal/CitizenReceiptPage').then((m) => ({
      default: m.CitizenReceiptPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const ContractorPortalPage = dynamic(
  () =>
    import('@/features/contractor-portal/ContractorPortalPage').then((m) => ({
      default: m.ContractorPortalPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

function HomeRouteInner() {
  const searchParams = useSearchParams()
  const qs = searchParams?.toString() ?? ''
  const search = qs ? `?${qs}` : ''
  const hash = typeof window !== 'undefined' ? window.location.hash : ''

  if (isRecoveryOrInviteCallbackLocation('/', search, hash)) {
    return <ForgotPasswordPage />
  }
  if (isAuthCallbackLocation('/', search, hash)) {
    return <CitizenPortal />
  }

  const legacyCitizenView = (searchParams?.get('view') ?? '').trim().toLowerCase()
  const hasLegacyCitizenIntent =
    CITIZEN_LEGACY_VIEW_KEYS.has(legacyCitizenView) ||
    Boolean(searchParams?.get('trackingRef') || searchParams?.get('ref'))

  if (hasLegacyCitizenIntent) {
    return <CitizenPortal />
  }

  return <HaldenLandingPage />
}

export function HomeRouteView() {
  return (
    <Suspense fallback={<HaldenLandingPage />}>
      <HomeRouteInner />
    </Suspense>
  )
}

export function ServicesRouteView({ slug }: { slug?: string }) {
  return <ServicesDirectoryPage slug={slug} />
}

export function TrackRouteView() {
  return <PublicTrackPage />
}

export function TraceRouteView({ shareToken }: { shareToken: string }) {
  return <PublicTraceViewerPage shareToken={decodeURIComponent(shareToken || '')} />
}

export function HelpRouteView() {
  return <HelpAndSupportPage />
}

export function PrivacyRouteView() {
  return <PrivacyPolicyPage />
}

export function TermsRouteView() {
  return <TermsOfUsePage />
}

export function AccessibilityRouteView() {
  return <AccessibilityStatementPage />
}

export function ExtensionConnectRouteView() {
  return <ExtensionConnectPage />
}

export function ReceiptRouteView() {
  return <CitizenReceiptPage />
}

export function ContractorRouteView() {
  return <ContractorPortalPage />
}

export { navigateSpa }
