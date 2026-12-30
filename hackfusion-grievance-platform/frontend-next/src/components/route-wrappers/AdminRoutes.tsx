'use client'

import dynamic from 'next/dynamic'
import { useSearchParams } from 'next/navigation'
import { Suspense } from 'react'
import { RouteLoadingFallback } from '@/components/next/RouteLoadingFallback'
import { mapAdminOpsTab } from '@/routes/routeRegistry'

const AdminLoginPage = dynamic(
  () => import('@/features/admin/AdminLoginPage').then((m) => ({ default: m.AdminLoginPage })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const AdminOperationsPage = dynamic(
  () =>
    import('@/features/admin/AdminOperationsPage').then((m) => ({
      default: m.AdminOperationsPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const AdminPeoplePage = dynamic(
  () => import('@/features/admin/AdminPeoplePage').then((m) => ({ default: m.AdminPeoplePage })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const AdminGovernancePage = dynamic(
  () =>
    import('@/features/admin/AdminGovernancePage').then((m) => ({
      default: m.AdminGovernancePage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const AdminSettingsPage = dynamic(
  () =>
    import('@/features/admin/AdminSettingsPage').then((m) => ({
      default: m.AdminSettingsPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const AdminDepartmentsPage = dynamic(
  () =>
    import('@/features/department-ai/AdminDepartmentsPage').then((m) => ({
      default: m.AdminDepartmentsPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const AdminAiEmployeesPage = dynamic(
  () =>
    import('@/features/department-ai/AdminAiEmployeesPage').then((m) => ({
      default: m.AdminAiEmployeesPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const AdminLiveOfficePage = dynamic(
  () =>
    import('@/features/agent-operations/pixel-workspace/AdminLiveOfficePage').then((m) => ({
      default: m.AdminLiveOfficePage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const AdminExecutionExplorerPage = dynamic(
  () =>
    import('@/features/agent-operations/AdminExecutionExplorerPage').then((m) => ({
      default: m.AdminExecutionExplorerPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

export function AdminLoginRouteView() {
  return <AdminLoginPage />
}

function AdminRootInner() {
  const searchParams = useSearchParams()
  const legacyTab = (searchParams?.get('view') ?? searchParams?.get('tab') ?? '')
    .trim()
    .toLowerCase()
  if (
    legacyTab === 'permissions' ||
    legacyTab === 'access_p6' ||
    legacyTab === 'retention' ||
    legacyTab === 'retention_p8' ||
    legacyTab === 'holds' ||
    legacyTab === 'suppressions'
  ) {
    return <AdminGovernancePage key="admin-gov-legacy" initialView={legacyTab} />
  }
  return (
    <AdminOperationsPage
      key="admin-ops-default"
      initialTab={mapAdminOpsTab(legacyTab || 'overview')}
      activeNavPath="/admin/operations"
    />
  )
}

export function AdminRootRouteView() {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <AdminRootInner />
    </Suspense>
  )
}

function AdminOperationsInner() {
  const searchParams = useSearchParams()
  return (
    <AdminOperationsPage
      key="admin-ops"
      initialTab={mapAdminOpsTab(searchParams?.get('view') ?? searchParams?.get('tab'))}
      activeNavPath="/admin/operations"
    />
  )
}

export function AdminOperationsRouteView() {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <AdminOperationsInner />
    </Suspense>
  )
}

function AdminLiveOfficeInner() {
  const searchParams = useSearchParams()
  return (
    <AdminLiveOfficePage
      key="admin-live-office"
      initialDepartmentId={searchParams?.get('dept')}
    />
  )
}

export function AdminLiveOfficeRouteView() {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <AdminLiveOfficeInner />
    </Suspense>
  )
}

export function AdminExecutionsRouteView({ runId }: { runId?: string }) {
  if (runId) {
    return (
      <AdminExecutionExplorerPage
        key={`admin-exec-${runId}`}
        selectedRunId={decodeURIComponent(runId)}
      />
    )
  }
  return <AdminExecutionExplorerPage key="admin-exec-list" />
}

export function AdminDepartmentsRouteView() {
  return <AdminDepartmentsPage />
}

function AdminDepartmentDetailInner({
  departmentKey,
  employeeStudioMode = false,
}: {
  departmentKey: string
  employeeStudioMode?: boolean
}) {
  const searchParams = useSearchParams()
  const decodedKey = decodeURIComponent(departmentKey)
  return (
    <AdminAiEmployeesPage
      key={`admin-dept-${decodedKey}-${employeeStudioMode ? 'emp' : 'ws'}`}
      departmentKey={decodedKey}
      initialSection={searchParams?.get('section') ?? searchParams?.get('tab')}
      employeeStudioMode={employeeStudioMode}
      activeNavPath="/admin/departments"
    />
  )
}

export function AdminDepartmentDetailRouteView({
  departmentKey,
  employeeStudioMode = false,
}: {
  departmentKey: string
  employeeStudioMode?: boolean
}) {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <AdminDepartmentDetailInner
        departmentKey={departmentKey}
        employeeStudioMode={employeeStudioMode}
      />
    </Suspense>
  )
}

export function AdminAiEmployeesRouteView() {
  return <AdminAiEmployeesPage key="admin-ai-legacy" activeNavPath="/admin/ai-employees" />
}

function AdminPeopleInner({ memberKey }: { memberKey?: string }) {
  const searchParams = useSearchParams()
  const decoded = memberKey ? decodeURIComponent(memberKey) : null
  return (
    <AdminPeoplePage
      key={`admin-people-${decoded ?? 'list'}`}
      initialView={searchParams?.get('view') ?? searchParams?.get('tab')}
      selectedMemberKey={decoded}
      activeNavPath="/admin/people"
    />
  )
}

export function AdminPeopleRouteView({ memberKey }: { memberKey?: string }) {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <AdminPeopleInner memberKey={memberKey} />
    </Suspense>
  )
}

function AdminGovernanceInner() {
  const searchParams = useSearchParams()
  return (
    <AdminGovernancePage
      key="admin-governance"
      initialView={searchParams?.get('view') ?? searchParams?.get('tab') ?? 'permissions'}
    />
  )
}

export function AdminGovernanceRouteView() {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <AdminGovernanceInner />
    </Suspense>
  )
}

export function AdminSettingsRouteView() {
  return <AdminSettingsPage key="admin-settings" />
}
