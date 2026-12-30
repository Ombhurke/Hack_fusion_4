'use client'

import dynamic from 'next/dynamic'
import { usePathname, useSearchParams } from 'next/navigation'
import { Suspense } from 'react'
import { RouteLoadingFallback } from '@/components/next/RouteLoadingFallback'
import {
  mapOfficerAnalyticsTab,
  mapOfficerReviewTab,
  resolveOfficerTrackingRef,
  type OfficerAnalyticsTabKey,
} from '@/routes/routeRegistry'

const OfficerRouteGuard = dynamic(
  () =>
    import('@/features/officer-portal/OfficerRouteGuard').then((m) => ({
      default: m.OfficerRouteGuard,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const AdminStaffRouteGuard = dynamic(
  () =>
    import('@/features/officer-portal/OfficerRouteGuard').then((m) => ({
      default: m.AdminStaffRouteGuard,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const OfficerCommandCenterPage = dynamic(
  () =>
    import('@/features/officer-portal/OfficerCommandCenterPage').then((m) => ({
      default: m.OfficerCommandCenterPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const AgenticCommandCenterPage = dynamic(
  () =>
    import('@/features/officer-portal/AgenticCommandCenterPage').then((m) => ({
      default: m.AgenticCommandCenterPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const OfficerInboxPage = dynamic(
  () =>
    import('@/features/officer-portal/OfficerInboxPage').then((m) => ({
      default: m.OfficerInboxPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const OfficerWorkQueuePage = dynamic(
  () =>
    import('@/features/officer-portal/OfficerWorkQueuePage').then((m) => ({
      default: m.OfficerWorkQueuePage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const OfficerAiCapabilitiesPage = dynamic(
  () =>
    import('@/features/department-ai/OfficerAiCapabilitiesPage').then((m) => ({
      default: m.OfficerAiCapabilitiesPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const AgentOperationsCenterPage = dynamic(
  () =>
    import('@/features/agent-operations/AgentOperationsCenterPage').then((m) => ({
      default: m.AgentOperationsCenterPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const OfficerAnalyticsHubPage = dynamic(
  () =>
    import('@/features/officer-portal/OfficerAnalyticsHubPage').then((m) => ({
      default: m.OfficerAnalyticsHubPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const AuditComparisonPanel = dynamic(
  () =>
    import('@/features/officer-portal/AuditComparisonPanel').then((m) => ({
      default: m.AuditComparisonPanel,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const OfficerWorkloadCalendar = dynamic(
  () =>
    import('@/features/officer-portal/OfficerWorkloadCalendar').then((m) => ({
      default: m.OfficerWorkloadCalendar,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const OfficerPriorityQueuePage = dynamic(
  () =>
    import('@/features/officer-portal/OfficerPriorityQueuePage').then((m) => ({
      default: m.OfficerPriorityQueuePage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const WorkOrdersManagementPage = dynamic(
  () =>
    import('@/features/work-orders/WorkOrdersManagementPage').then((m) => ({
      default: m.WorkOrdersManagementPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const OfficerProfileSettingsPage = dynamic(
  () =>
    import('@/features/officer-portal/OfficerProfileSettingsPage').then((m) => ({
      default: m.OfficerProfileSettingsPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

export function OfficerLayoutGuard({ children }: { children: React.ReactNode }) {
  return <OfficerRouteGuard>{children}</OfficerRouteGuard>
}

function OfficerRootInner() {
  const pathname = usePathname() || '/officer'
  const searchParams = useSearchParams()
  const qs = searchParams?.toString() ?? ''
  const search = qs ? `?${qs}` : ''
  const officerView = (searchParams?.get('view') ?? '').trim().toLowerCase()
  const officerTab = searchParams?.get('tab')
  const officerTrackingRef = resolveOfficerTrackingRef(pathname, search)

  if (officerTrackingRef && !officerView && !officerTab) {
    return (
      <OfficerWorkQueuePage
        key={`ref-${officerTrackingRef}`}
        initialTrackingRef={officerTrackingRef}
      />
    )
  }
  if (officerView === 'inbox' || officerTab === 'inbox') {
    return <OfficerInboxPage />
  }
  return <OfficerCommandCenterPage />
}

export function OfficerRootRouteView() {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <OfficerRootInner />
    </Suspense>
  )
}

export function OfficerAgenticRouteView() {
  return <AgenticCommandCenterPage />
}

function OfficerInboxInner({ mode }: { mode: 'inbox' | 'escalations' | 'corrections' }) {
  const searchParams = useSearchParams()
  if (mode === 'corrections') {
    return <OfficerInboxPage key="corrections" initialSection="corrections" />
  }
  if (mode === 'escalations') {
    const officerView = (searchParams?.get('view') ?? '').trim().toLowerCase()
    const officerTab = searchParams?.get('tab')
    const mapped = mapOfficerReviewTab(officerTab ?? officerView)
    const section =
      mapped === 'corrections'
        ? 'corrections'
        : mapped === 'triage' || mapped === 'related_incidents'
          ? 'triage'
          : 'escalations'
    return <OfficerInboxPage key={`escalations-${section}`} initialSection={section} />
  }
  return <OfficerInboxPage />
}

export function OfficerInboxRouteView({
  mode = 'inbox',
}: {
  mode?: 'inbox' | 'escalations' | 'corrections'
}) {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <OfficerInboxInner mode={mode} />
    </Suspense>
  )
}

function OfficerWorkQueueInner({ trackingRef }: { trackingRef?: string }) {
  const pathname = usePathname() || '/officer/grievances'
  const searchParams = useSearchParams()
  const qs = searchParams?.toString() ?? ''
  const search = qs ? `?${qs}` : ''
  const officerView = (searchParams?.get('view') ?? '').trim().toLowerCase()
  const resolvedRef = trackingRef
    ? decodeURIComponent(trackingRef)
    : resolveOfficerTrackingRef(pathname, search)

  if (trackingRef) {
    return (
      <OfficerWorkQueuePage
        key={`case-${resolvedRef ?? 'unknown'}`}
        initialTrackingRef={resolvedRef}
      />
    )
  }

  return (
    <OfficerWorkQueuePage
      key={`queue-${officerView || 'all'}`}
      initialViewMode={
        officerView === 'priority' || officerView === 'sla' ? 'priority_queue' : 'work_queue'
      }
      initialTrackingRef={resolvedRef}
    />
  )
}

export function OfficerWorkQueueRouteView({ trackingRef }: { trackingRef?: string }) {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <OfficerWorkQueueInner trackingRef={trackingRef} />
    </Suspense>
  )
}

export function OfficerAiRouteView() {
  return <OfficerAiCapabilitiesPage />
}

export function OfficerAiOperationsRouteView() {
  return (
    <AdminStaffRouteGuard>
      <AgentOperationsCenterPage />
    </AdminStaffRouteGuard>
  )
}

function OfficerAnalyticsInner({ fixedTab }: { fixedTab?: OfficerAnalyticsTabKey }) {
  const searchParams = useSearchParams()
  const officerView = (searchParams?.get('view') ?? '').trim().toLowerCase()
  const officerTab = searchParams?.get('tab')
  const tab = fixedTab ?? mapOfficerAnalyticsTab(officerTab ?? officerView)
  return <OfficerAnalyticsHubPage key={`analytics-${tab}`} initialTab={tab} />
}

export function OfficerAnalyticsRouteView({ fixedTab }: { fixedTab?: OfficerAnalyticsTabKey }) {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <OfficerAnalyticsInner fixedTab={fixedTab} />
    </Suspense>
  )
}

export function OfficerAuditRouteView() {
  return <AuditComparisonPanel />
}

export function OfficerCalendarRouteView() {
  return <OfficerWorkloadCalendar />
}

export function OfficerPriorityRouteView() {
  return <OfficerPriorityQueuePage />
}

export function OfficerWorkOrdersRouteView() {
  return <WorkOrdersManagementPage />
}

function OfficerProfileSettingsInner({ fixedMode }: { fixedMode?: 'profile' | 'settings' }) {
  const searchParams = useSearchParams()
  const mode = fixedMode ?? (searchParams?.get('section') === 'profile' ? 'profile' : 'settings')
  return <OfficerProfileSettingsPage mode={mode} />
}

export function OfficerProfileSettingsRouteView({
  fixedMode,
}: {
  fixedMode?: 'profile' | 'settings'
}) {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <OfficerProfileSettingsInner fixedMode={fixedMode} />
    </Suspense>
  )
}
