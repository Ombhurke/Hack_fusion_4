import React, { useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { StatusBadge, type BadgeTone } from '../../components/ui'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { useAutoRefresh } from '../../hooks/useAutoRefresh'
import { useLocale } from '../../i18n/localeContextState'
import {
  processAuthCallbackAndRestoreSession,
  signOutAndRedirectToLogin,
  subscribeCitizenAuthState,
  type CitizenAuthSession,
} from '../../services/authService'
import { StaffScopeContext } from '../../services/staffScopeContext'
import { CitizenLoginPage } from '../public/AuthPages'
import { getOfficerNavItems, getOfficerUserMenuItems } from '../officer-portal/officerNav'
import { getCachedOfficerIsAdmin } from '../officer-portal/officerScopeCache'
import { OfficerContentSkeleton, OfficerShellSkeleton } from '../officer-portal/OfficerSkeleton'
import { ContractorDetailDrawer } from './ContractorDetailDrawer'
import { ContractorDiscoveryPanel } from './ContractorDiscoveryPanel'
import { WorkOrderDetailDrawer } from './WorkOrderDetailDrawer'
import {
  assignWorkOrderContractor,
  createContractorProfile,
  createWorkOrder,
  fetchContractorDirectory,
  fetchContractorPerformance,
  fetchSuitableContractors,
  fetchWorkOrdersWorkspace,
  reassignWorkOrderContractor,
  toggleContractorActiveStatus,
  transitionWorkOrderStatus,
  updateContractorProfile,
  type ContractorAvailabilityStatus,
  type ContractorDirectoryRecord,
  type ContractorDirectoryResponse,
  type ContractorDiscoveryCandidate,
  type ContractorPerformanceItem,
  type ContractorSuitabilityItem,
  type ContractorVerificationStatus,
  type WorkOrderItem,
  type WorkOrderStatus,
  type WorkOrderWorkspaceResponse,
} from './workOrdersApi'

type WorkspaceTab = 'work_orders' | 'discovery' | 'contractors' | 'performance'

const ALL_WORK_ORDER_STATUSES: WorkOrderStatus[] = [
  'DRAFT',
  'READY_FOR_ASSIGNMENT',
  'ASSIGNED',
  'AWAITING_CONFIRMATION',
  'ACCEPTED',
  'REJECTED',
  'IN_PROGRESS',
  'ON_HOLD',
  'COMPLETION_SUBMITTED',
  'COMPLETED',
  'OVERDUE',
  'CANCELLED',
  'REASSIGNED',
]

function workOrderTone(st: string, overdue = false): BadgeTone {
  if (overdue || st === 'OVERDUE' || st === 'REJECTED' || st === 'CANCELLED') return 'danger'
  if (st === 'COMPLETED') return 'success'
  if (
    st === 'AWAITING_CONFIRMATION' ||
    st === 'ON_HOLD' ||
    st === 'COMPLETION_SUBMITTED' ||
    st === 'REASSIGNED'
  ) {
    return 'warning'
  }
  if (st === 'ACCEPTED' || st === 'IN_PROGRESS' || st === 'ASSIGNED') return 'info'
  return 'neutral'
}

function availabilityTone(av: ContractorAvailabilityStatus, isActive: boolean): BadgeTone {
  if (!isActive || av === 'UNAVAILABLE' || av === 'ON_LEAVE') return 'danger'
  if (av === 'BUSY') return 'warning'
  return 'success'
}

function isoDateOffset(days: number): string {
  const d = new Date(Date.now() + days * 86_400_000)
  return d.toISOString().slice(0, 10)
}

function isoLocalDateTimeOffset(hours: number): string {
  const d = new Date(Date.now() + hours * 3_600_000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

export const WorkOrdersManagementContent: React.FC = () => {
  const { formatDateTime } = useLocale()
  const staffScope = useContext(StaffScopeContext)
  const isAdmin = Boolean(staffScope?.isAdmin) || getCachedOfficerIsAdmin()

  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState(true)
  const [activeTab, setActiveTab] = useState<WorkspaceTab>('work_orders')
  const [selectedDeptId, setSelectedDeptId] = useState<string>('')

  // Data state
  const [woData, setWoData] = useState<WorkOrderWorkspaceResponse | null>(null)
  const [dirData, setDirData] = useState<ContractorDirectoryResponse | null>(null)
  const [perfItems, setPerfItems] = useState<ContractorPerformanceItem[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<{ kind: 'success' | 'error'; text: string } | null>(null)
  const [busy, setBusy] = useState(false)

  // Work Order filters
  const [woSearch, setWoSearch] = useState('')
  const [woStatusFilter, setWoStatusFilter] = useState<string>('')
  const [woPriorityFilter, setWoPriorityFilter] = useState<string>('')
  const [woOverdueOnly, setWoOverdueOnly] = useState(false)

  // Create Work Order modal/form state
  const [showCreateWo, setShowCreateWo] = useState(false)
  const [woGrievanceRef, setWoGrievanceRef] = useState('')
  const [woInstructions, setWoInstructions] = useState('')
  const [woSkillsInput, setWoSkillsInput] = useState('')
  const [woContractorId, setWoContractorId] = useState('')
  const [woVisitDate, setWoVisitDate] = useState(isoDateOffset(1))
  const [woWinStart, setWoWinStart] = useState('10:00')
  const [woWinEnd, setWoWinEnd] = useState('13:00')
  const [woResDeadline, setWoResDeadline] = useState(isoLocalDateTimeOffset(48))
  const [candidates, setCandidates] = useState<ContractorSuitabilityItem[] | null>(null)

  // Inline Work Order actions
  const [assignTarget, setAssignTarget] = useState<WorkOrderItem | null>(null)
  const [assignConId, setAssignConId] = useState('')
  const [assignVisitDate, setAssignVisitDate] = useState(isoDateOffset(1))
  const [assignWinStart, setAssignWinStart] = useState('10:00')
  const [assignWinEnd, setAssignWinEnd] = useState('13:00')
  const [assignResDl, setAssignResDl] = useState(isoLocalDateTimeOffset(48))

  const [reassignTarget, setReassignTarget] = useState<WorkOrderItem | null>(null)
  const [reassignConId, setReassignConId] = useState('')
  const [reassignReason, setReassignReason] = useState('')

  const [transitionTarget, setTransitionTarget] = useState<{
    wo: WorkOrderItem
    toStatus: WorkOrderStatus
  } | null>(null)
  const [transitionReason, setTransitionReason] = useState('')
  const [expandedTimelineId, setExpandedTimelineId] = useState<string | null>(null)

  // Directory filters & CRUD state
  const [dirSearch, setDirSearch] = useState('')
  const [dirAvailFilter, setDirAvailFilter] = useState('')
  const [dirIncludeInactive, setDirIncludeInactive] = useState(true)
  const [showAddContractor, setShowAddContractor] = useState(false)
  const [newConDeptId, setNewConDeptId] = useState('')
  const [newConName, setNewConName] = useState('')
  const [newConEmail, setNewConEmail] = useState('')
  const [newConPhone, setNewConPhone] = useState('')
  const [newConDesignation, setNewConDesignation] = useState('')
  const [newConTeam, setNewConTeam] = useState('')
  const [newConZone, setNewConZone] = useState('')
  const [newConSkills, setNewConSkills] = useState('')
  const [newConOrg, setNewConOrg] = useState('')
  const [newConServiceAreas, setNewConServiceAreas] = useState('')
  const [newConVer, setNewConVer] = useState<ContractorVerificationStatus>('VERIFIED')
  const [newConLat, setNewConLat] = useState('')
  const [newConLon, setNewConLon] = useState('')
  const [newConRadiusKm, setNewConRadiusKm] = useState('')
  const [newConAvail, setNewConAvail] = useState<ContractorAvailabilityStatus>('AVAILABLE')
  const [newConMaxJobs, setNewConMaxJobs] = useState(5)

  const [editContractor, setEditContractor] = useState<ContractorDirectoryRecord | null>(null)
  const [editConAvail, setEditConAvail] = useState<ContractorAvailabilityStatus>('AVAILABLE')
  const [editConVer, setEditConVer] = useState<ContractorVerificationStatus>('VERIFIED')
  const [editConSkills, setEditConSkills] = useState('')
  const [editConServiceAreas, setEditConServiceAreas] = useState('')
  const [editConMaxJobs, setEditConMaxJobs] = useState(5)
  const [editConZone, setEditConZone] = useState('')
  const [editConPhone, setEditConPhone] = useState('')

  const [detailContractorId, setDetailContractorId] = useState<string | null>(null)
  const [detailWorkOrder, setDetailWorkOrder] = useState<WorkOrderItem | null>(null)

  useEffect(() => {
    let active = true
    void processAuthCallbackAndRestoreSession().then((res) => {
      if (!active) return
      setAuthSession(res.session)
      setAuthChecking(false)
    })
    const unsub = subscribeCitizenAuthState((next) => {
      if (!active) return
      setAuthSession(next)
    })
    return () => {
      active = false
      unsub()
    }
  }, [])

  const loadAll = useCallback(async (silent = false) => {
    if (!silent) {
      setLoading(true)
      setError(null)
    }
    try {
      const [ws, dir, perf] = await Promise.all([
        fetchWorkOrdersWorkspace({
          departmentId: selectedDeptId || undefined,
          status: woStatusFilter || undefined,
          priority: woPriorityFilter || undefined,
          overdueOnly: woOverdueOnly || undefined,
          search: woSearch || undefined,
        }),
        fetchContractorDirectory({
          departmentId: selectedDeptId || undefined,
          includeInactive: dirIncludeInactive,
          availability: dirAvailFilter || undefined,
          search: dirSearch || undefined,
        }),
        fetchContractorPerformance(selectedDeptId || undefined),
      ])
      setWoData(ws)
      setDirData(dir)
      setPerfItems(perf.items)
      if (!newConDeptId && dir.departments.length > 0) {
        setNewConDeptId(dir.departments[0].department_id)
      }
      if (!woGrievanceRef) {
        const firstEligible = ws.eligible_grievances.find((g) => !g.has_active_work_order)
        if (firstEligible) setWoGrievanceRef(firstEligible.tracking_ref)
      }
    } catch (err) {
      if (!silent) {
        setError(err instanceof Error ? err.message : 'Unable to load Work Orders workspace.')
      }
    } finally {
      if (!silent) {
        setLoading(false)
      }
    }
  }, [
    selectedDeptId,
    woStatusFilter,
    woPriorityFilter,
    woOverdueOnly,
    woSearch,
    dirIncludeInactive,
    dirAvailFilter,
    dirSearch,
    newConDeptId,
    woGrievanceRef,
  ])

  useEffect(() => {
    if (!authSession?.isAuthenticated) return
    void loadAll(false)
  }, [authSession?.isAuthenticated, loadAll])

  useAutoRefresh(
    () => loadAll(true),
    Boolean(authSession?.isAuthenticated && !busy && !showCreateWo && !showAddContractor && !editContractor),
    4000,
  )

  const selectedGrievanceObj = useMemo(
    () => woData?.eligible_grievances.find((g) => g.tracking_ref === woGrievanceRef) ?? null,
    [woData?.eligible_grievances, woGrievanceRef],
  )

  const k = woData?.kpis
  const v4Tasks = useMemo(() => woData?.v4_tasks ?? [], [woData?.v4_tasks])
  const filteredV4Tasks = useMemo(() => {
    const q = woSearch.trim().toLowerCase()
    return v4Tasks.filter((t) => {
      if (woStatusFilter && t.status !== woStatusFilter) return false
      if (woPriorityFilter && t.priority !== woPriorityFilter) return false
      if (woOverdueOnly && !t.is_overdue) return false
      if (
        q &&
        !t.title.toLowerCase().includes(q) &&
        !t.task_id.toLowerCase().includes(q) &&
        !(t.tracking_ref ?? '').toLowerCase().includes(q) &&
        !(t.responsible_label ?? '').toLowerCase().includes(q)
      ) {
        return false
      }
      return true
    })
  }, [v4Tasks, woSearch, woStatusFilter, woPriorityFilter, woOverdueOnly])

  const liveKpis = useMemo(() => {
    if (!k) return null
    const v4Planned = v4Tasks.filter((t) => t.status === 'PLANNED').length
    const v4Dispatched = v4Tasks.filter((t) => t.status === 'DISPATCHED').length
    const v4Active = v4Tasks.filter((t) =>
      ['ACKNOWLEDGED', 'ACCEPTED', 'IN_PROGRESS'].includes(t.status),
    ).length
    const v4Overdue = v4Tasks.filter((t) => t.is_overdue).length
    return {
      total: k.total_work_orders + v4Tasks.length,
      draftOrReady: k.draft_or_ready + v4Planned,
      awaiting: k.assigned_or_awaiting + v4Dispatched,
      inProgress: k.accepted_or_in_progress + v4Active,
      overdue: k.overdue + v4Overdue,
      activeContractors: k.active_contractors,
    }
  }, [k, v4Tasks])

  const handleEvaluateSuitability = async (
    deptId: string,
    gRef: string,
    vDate: string,
    ws: string,
    we: string,
  ) => {
    setBusy(true)
    setNotice(null)
    try {
      const list = await fetchSuitableContractors({
        departmentId: deptId,
        grievanceRefOrId: gRef || undefined,
        visitDate: vDate || undefined,
        visitWindowStart: ws ? `${ws}:00` : undefined,
        visitWindowEnd: we ? `${we}:00` : undefined,
      })
      setCandidates(list)
    } catch (err) {
      setNotice({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Could not evaluate contractor suitability.',
      })
    } finally {
      setBusy(false)
    }
  }

  const handleCreateWorkOrder = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setNotice(null)
    try {
      const skills = woSkillsInput
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean)
      const created = await createWorkOrder({
        grievance_ref_or_id: woGrievanceRef.trim(),
        work_instructions: woInstructions.trim(),
        required_skills: skills,
        initial_status: 'READY_FOR_ASSIGNMENT',
        contractor_contact_id: woContractorId || null,
        visit_date: woContractorId ? woVisitDate : null,
        visit_window_start: woContractorId ? `${woWinStart}:00` : null,
        visit_window_end: woContractorId ? `${woWinEnd}:00` : null,
        resolution_deadline: new Date(woResDeadline).toISOString(),
      })
      setShowCreateWo(false)
      setWoInstructions('')
      setWoSkillsInput('')
      setWoContractorId('')
      setCandidates(null)
      setNotice({
        kind: 'success',
        text: `Work Order ${created.work_order_number} created (${created.status}).`,
      })
      await loadAll()
    } catch (err) {
      setNotice({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to create work order.',
      })
    } finally {
      setBusy(false)
    }
  }

  const handleAssignContractor = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!assignTarget || !assignConId) return
    setBusy(true)
    setNotice(null)
    try {
      const updated = await assignWorkOrderContractor(assignTarget.id, {
        contractor_contact_id: assignConId,
        visit_date: assignVisitDate,
        visit_window_start: `${assignWinStart}:00`,
        visit_window_end: `${assignWinEnd}:00`,
        resolution_deadline: new Date(assignResDl).toISOString(),
      })
      setAssignTarget(null)
      setAssignConId('')
      setNotice({
        kind: 'success',
        text: `Assigned ${updated.contractor_name ?? 'contractor'} to ${updated.work_order_number}.`,
      })
      await loadAll()
    } catch (err) {
      setNotice({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Assignment failed.',
      })
    } finally {
      setBusy(false)
    }
  }

  const handleTransitionCommit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!transitionTarget) return
    setBusy(true)
    setNotice(null)
    try {
      const updated = await transitionWorkOrderStatus(
        transitionTarget.wo.id,
        transitionTarget.toStatus,
        transitionReason.trim(),
      )
      setTransitionTarget(null)
      setTransitionReason('')
      setNotice({
        kind: 'success',
        text: `${updated.work_order_number} transitioned to ${updated.status}.`,
      })
      await loadAll()
    } catch (err) {
      setNotice({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Lifecycle transition blocked.',
      })
    } finally {
      setBusy(false)
    }
  }

  const handleReassignSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!reassignTarget || !reassignConId) return
    setBusy(true)
    setNotice(null)
    try {
      const replacement = await reassignWorkOrderContractor(reassignTarget.id, {
        new_contractor_contact_id: reassignConId,
        reason: reassignReason.trim(),
      })
      setReassignTarget(null)
      setReassignConId('')
      setReassignReason('')
      setNotice({
        kind: 'success',
        text: `Reassigned to ${replacement.work_order_number} (${replacement.contractor_name ?? 'contractor'}).`,
      })
      await loadAll()
    } catch (err) {
      setNotice({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to reassign work order.',
      })
    } finally {
      setBusy(false)
    }
  }

  const handleAddContractor = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setNotice(null)
    try {
      const created = await createContractorProfile({
        department_id: newConDeptId,
        full_name: newConName.trim(),
        organization_name: newConOrg.trim() || undefined,
        email: newConEmail.trim() || undefined,
        phone: newConPhone.trim() || undefined,
        designation: newConDesignation.trim() || undefined,
        field_team: newConTeam.trim() || undefined,
        zone_or_ward: newConZone.trim() || undefined,
        skills: newConSkills
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
        service_categories: [],
        service_areas: newConServiceAreas
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
        base_latitude: newConLat.trim() ? Number(newConLat.trim()) : undefined,
        base_longitude: newConLon.trim() ? Number(newConLon.trim()) : undefined,
        service_radius_km: newConRadiusKm.trim() ? Number(newConRadiusKm.trim()) : undefined,
        verification_status: newConVer,
        availability_status: newConAvail,
        max_concurrent_work_orders: newConMaxJobs,
      })
      setShowAddContractor(false)
      setNewConName('')
      setNewConOrg('')
      setNewConEmail('')
      setNewConPhone('')
      setNewConSkills('')
      setNewConServiceAreas('')
      setNewConLat('')
      setNewConLon('')
      setNewConRadiusKm('')
      setNotice({
        kind: 'success',
        text: `Contractor '${created.full_name}' registered in department directory.`,
      })
      await loadAll()
    } catch (err) {
      setNotice({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to create contractor.',
      })
    } finally {
      setBusy(false)
    }
  }

  const handleSaveEditContractor = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!editContractor) return
    setBusy(true)
    setNotice(null)
    try {
      const updated = await updateContractorProfile(editContractor.id, {
        availability_status: editConAvail,
        verification_status: editConVer,
        skills: editConSkills
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
        service_areas: editConServiceAreas
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
        max_concurrent_work_orders: editConMaxJobs,
        zone_or_ward: editConZone.trim(),
        phone: editConPhone.trim() || undefined,
      })
      setEditContractor(null)
      setNotice({
        kind: 'success',
        text: `Updated profile for ${updated.full_name}.`,
      })
      await loadAll()
    } catch (err) {
      setNotice({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to update contractor.',
      })
    } finally {
      setBusy(false)
    }
  }

  const handleToggleContractorActive = async (c: ContractorDirectoryRecord) => {
    setBusy(true)
    setNotice(null)
    try {
      const updated = await toggleContractorActiveStatus(
        c.id,
        !c.is_active,
        c.is_active ? 'Deactivated by officer directory review' : 'Reactivated by officer',
      )
      setNotice({
        kind: 'success',
        text: `${updated.full_name} is now ${updated.is_active ? 'ACTIVE' : 'INACTIVE'}.`,
      })
      await loadAll()
    } catch (err) {
      setNotice({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to change contractor status.',
      })
    } finally {
      setBusy(false)
    }
  }

  if (authChecking) {
    return (
      <OfficerShellSkeleton
        label="Loading Work Orders & Contractors..."
        activePath="/officer/work-orders"
      />
    )
  }

  if (!authSession?.isAuthenticated) {
    return (
      <div className="min-h-screen bg-[var(--ls-surface-subtle)]">
        <CitizenLoginPage initialMode="officer" />
      </div>
    )
  }

  return (
    <WorkspaceShell
      workspaceLabel="OFFICER WORKSPACE"
      title="Work Orders"
      subtitle="Live field orders and contractor availability."
      navItems={getOfficerNavItems('/officer/work-orders', { isAdmin })}
      userMenuItems={getOfficerUserMenuItems()}
      userLabel={authSession.email}
      onSignOut={() => void signOutAndRedirectToLogin('/officer/work-orders')}
      showEmergencyCall={false}
    >
      <div className="space-y-4">
        {/* Controls & Tab Bar */}
        <section className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-2.5 shadow-xs">
          <div className="flex flex-wrap items-center gap-2">
            <select
              id="wo-dept-scope"
              aria-label="Department"
              value={selectedDeptId}
              onChange={(e) => setSelectedDeptId(e.target.value)}
              className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
            >
              <option value="">All departments</option>
              {(dirData?.departments ?? []).map((d) => (
                <option key={d.department_id} value={d.department_id}>
                  {d.department_name}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => void loadAll(false)}
              className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
            >
              Refresh
            </button>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-state-success-fg)]">
              <span className="h-1.5 w-1.5 rounded-full bg-[var(--ls-state-success-icon)]" />
              Live
            </span>
          </div>

          <div
            role="tablist"
            aria-label="Work Order Sections"
            className="inline-flex rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-0.5"
          >
            {(
              [
                ['work_orders', 'Work Orders'],
                ['discovery', 'Map'],
                ['contractors', 'Contractors'],
                ['performance', 'Performance'],
              ] as Array<[WorkspaceTab, string]>
            ).map(([tabKey, label]) => (
              <button
                key={tabKey}
                type="button"
                role="tab"
                aria-selected={activeTab === tabKey}
                onClick={() => setActiveTab(tabKey)}
                className={`rounded px-3 py-1.5 text-xs font-medium ${
                  activeTab === tabKey
                    ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                    : 'text-[var(--ls-ink)] hover:bg-[var(--ls-surface)]'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </section>

        {notice ? (
          <div
            role="status"
            className={`rounded-lg border px-4 py-3 text-xs ${
              notice.kind === 'error'
                ? 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
                : 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
            }`}
          >
            {notice.text}
          </div>
        ) : null}

        {error ? (
          <div
            role="alert"
            className="flex items-center justify-between gap-3 rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-4 text-xs text-[var(--ls-state-danger-fg)]"
          >
            <span>{error}</span>
            <button
              type="button"
              onClick={() => void loadAll()}
              className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-3 py-1 font-medium"
            >
              Retry
            </button>
          </div>
        ) : null}

        {/* KPI Bar */}
        {liveKpis ? (
          <section
            aria-label="Work Order KPIs"
            className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6"
          >
            {[
              { label: 'Total', value: liveKpis.total, tone: 'text-[var(--ls-heading)]' },
              { label: 'Planned / Ready', value: liveKpis.draftOrReady, tone: 'text-[var(--ls-ink-secondary)]' },
              { label: 'Dispatched', value: liveKpis.awaiting, tone: 'text-[var(--ls-state-warning-fg)]' },
              { label: 'Active', value: liveKpis.inProgress, tone: 'text-[var(--ls-ink)]' },
              { label: 'Overdue', value: liveKpis.overdue, tone: 'text-[var(--ls-state-danger-fg)]' },
              { label: 'Contractors', value: liveKpis.activeContractors, tone: 'text-[var(--ls-state-success-fg)]' },
            ].map((card) => (
              <div
                key={card.label}
                className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3.5 py-2.5 shadow-xs"
              >
                <span className="block text-[11px] font-medium text-[var(--ls-muted)]">
                  {card.label}
                </span>
                <span
                  className={`mt-0.5 block font-mono text-xl font-semibold tabular-nums ${card.tone}`}
                >
                  {card.value}
                </span>
              </div>
            ))}
          </section>
        ) : null}

        {loading && !woData ? (
          <OfficerContentSkeleton label="Loading Work Orders & Contractors..." />
        ) : null}

        {/* TAB 1: WORK ORDERS */}
        {activeTab === 'work_orders' && woData ? (
          <div className="space-y-4">
            {/* Search & Filters + Create Trigger */}
            <section className="flex flex-wrap items-end justify-between gap-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 shadow-xs">
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="search"
                  aria-label="Search work orders"
                  value={woSearch}
                  onChange={(e) => setWoSearch(e.target.value)}
                  placeholder="Search WO ID, LS ref, title, contractor..."
                  className="w-64 rounded border border-[var(--ls-border)] px-2.5 py-1.5 text-xs"
                />
                <select
                  aria-label="Filter by work order status"
                  value={woStatusFilter}
                  onChange={(e) => setWoStatusFilter(e.target.value)}
                  className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
                >
                  <option value="">All Lifecycle Statuses</option>
                  {ALL_WORK_ORDER_STATUSES.map((st) => (
                    <option key={st} value={st}>
                      {st}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="Filter by priority"
                  value={woPriorityFilter}
                  onChange={(e) => setWoPriorityFilter(e.target.value)}
                  className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
                >
                  <option value="">All Priorities</option>
                  {['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'].map((pr) => (
                    <option key={pr} value={pr}>
                      {pr}
                    </option>
                  ))}
                </select>
                <label className="inline-flex items-center gap-1.5 text-xs text-[var(--ls-ink)]">
                  <input
                    type="checkbox"
                    checked={woOverdueOnly}
                    onChange={(e) => setWoOverdueOnly(e.target.checked)}
                  />
                  Overdue only
                </label>
              </div>
              <button
                type="button"
                onClick={() => setShowCreateWo((v) => !v)}
                className="rounded bg-[var(--ls-brand)] px-3.5 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
              >
                {showCreateWo ? 'Close Form' : '+ Generate Work Order'}
              </button>
            </section>

            {/* Create Work Order Form */}
            {showCreateWo ? (
              <form
                onSubmit={(e) => void handleCreateWorkOrder(e)}
                className="space-y-3 rounded-lg border border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)]/40 p-4 text-xs"
              >
                <h2 className="text-sm font-semibold text-[var(--ls-heading)]">
                  Generate Work Order from Approved Grievance
                </h2>
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                  <div>
                    <label
                      htmlFor="wo-grievance-select"
                      className="mb-1 block font-medium text-[var(--ls-ink)]"
                    >
                      Officer-Approved Grievance (ASSIGNED / IN_PROGRESS / REOPENED)
                    </label>
                    <select
                      id="wo-grievance-select"
                      value={woGrievanceRef}
                      onChange={(e) => setWoGrievanceRef(e.target.value)}
                      required
                      className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                    >
                      <option value="">-- Select Approved Grievance --</option>
                      {woData.eligible_grievances.map((g) => (
                        <option
                          key={g.grievance_id}
                          value={g.tracking_ref}
                          disabled={g.has_active_work_order}
                        >
                          {g.tracking_ref} ({g.status} · {g.priority}) — {g.title}
                          {g.has_active_work_order ? ' [Has Active Work Order]' : ''}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label htmlFor="wo-skills" className="mb-1 block font-medium text-[var(--ls-ink)]">
                      Required Skills (comma-separated)
                    </label>
                    <input
                      id="wo-skills"
                      type="text"
                      value={woSkillsInput}
                      onChange={(e) => setWoSkillsInput(e.target.value)}
                      placeholder="e.g. drainage clearance, pipeline repair"
                      className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                    />
                  </div>
                </div>
                <div>
                  <label htmlFor="wo-instructions" className="mb-1 block font-medium text-[var(--ls-ink)]">
                    Work Instructions (min 5 chars)
                  </label>
                  <textarea
                    id="wo-instructions"
                    rows={2}
                    required
                    minLength={5}
                    value={woInstructions}
                    onChange={(e) => setWoInstructions(e.target.value)}
                    placeholder="Inspect junction valve, restore flow, and upload verification photo."
                    className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  />
                </div>

                <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
                  <div>
                    <label className="mb-1 block font-medium text-[var(--ls-ink)]">Visit Date</label>
                    <input
                      type="date"
                      value={woVisitDate}
                      onChange={(e) => setWoVisitDate(e.target.value)}
                      className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block font-medium text-[var(--ls-ink)]">Window Start</label>
                    <input
                      type="time"
                      value={woWinStart}
                      onChange={(e) => setWoWinStart(e.target.value)}
                      className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block font-medium text-[var(--ls-ink)]">Window End</label>
                    <input
                      type="time"
                      value={woWinEnd}
                      onChange={(e) => setWoWinEnd(e.target.value)}
                      className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block font-medium text-[var(--ls-ink)]">
                      Resolution Deadline
                    </label>
                    <input
                      type="datetime-local"
                      value={woResDeadline}
                      onChange={(e) => setWoResDeadline(e.target.value)}
                      className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                    />
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-3">
                  <div className="flex-1 min-w-[240px]">
                    <label className="mb-1 block font-medium text-[var(--ls-ink)]">
                      Optional Initial Contractor Assignment
                    </label>
                    <select
                      value={woContractorId}
                      onChange={(e) => setWoContractorId(e.target.value)}
                      className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                    >
                      <option value="">Leave as READY_FOR_ASSIGNMENT (Assign later)</option>
                      {woData.contractors.map((c) => (
                        <option
                          key={c.id}
                          value={c.id}
                          disabled={!c.is_eligible_for_assignment}
                        >
                          {c.full_name} ({c.department_name} · Load {c.active_work_orders_count}/
                          {c.max_concurrent_work_orders} · {c.availability_status}
                          {!c.is_active ? ' · INACTIVE' : ''})
                        </option>
                      ))}
                    </select>
                  </div>
                  {selectedGrievanceObj ? (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        void handleEvaluateSuitability(
                          selectedGrievanceObj.department_id,
                          selectedGrievanceObj.tracking_ref,
                          woVisitDate,
                          woWinStart,
                          woWinEnd,
                        )
                      }
                      className="mt-5 rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
                    >
                      Rank Suitable Contractors
                    </button>
                  ) : null}
                  <button
                    type="submit"
                    disabled={busy || !woGrievanceRef || woInstructions.trim().length < 5}
                    className="mt-5 rounded bg-[var(--ls-brand)] px-4 py-1.5 font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
                  >
                    Create Work Order
                  </button>
                </div>

                {candidates ? (
                  <div className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] p-3 space-y-1.5">
                    <p className="font-semibold text-[var(--ls-heading)]">
                      Suitability &amp; Workload Ranking ({candidates.length} department contractor(s))
                    </p>
                    {candidates.map((cand) => (
                      <div
                        key={cand.contractor.id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2.5 py-1.5"
                      >
                        <div>
                          <span className="font-medium text-[var(--ls-heading)]">
                            {cand.contractor.full_name}
                          </span>{' '}
                          <span className="font-mono text-[11px] text-[var(--ls-state-info-fg)]">
                            Score {cand.suitability_score}/100
                          </span>{' '}
                          · {cand.match_reasons.join(', ')}
                          {cand.blocking_reasons.length > 0 ? (
                            <span className="ml-2 text-[var(--ls-state-danger-fg)]">
                              [Blocked: {cand.blocking_reasons.join('; ')}]
                            </span>
                          ) : null}
                        </div>
                        {cand.eligible ? (
                          <button
                            type="button"
                            onClick={() => setWoContractorId(cand.contractor.id)}
                            className="rounded border border-[var(--ls-border-strong)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-state-info-bg)]"
                          >
                            Select
                          </button>
                        ) : null}
                      </div>
                    ))}
                  </div>
                ) : null}
              </form>
            ) : null}

            {/* Inline Assign Panel */}
            {assignTarget ? (
              <form
                onSubmit={(e) => void handleAssignContractor(e)}
                className="space-y-3 rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)]/50 p-4 text-xs"
              >
                <div className="flex items-center justify-between">
                  <p className="font-semibold text-[var(--ls-heading)]">
                    Assign Contractor to {assignTarget.work_order_number} ({assignTarget.tracking_ref})
                  </p>
                  <button
                    type="button"
                    onClick={() => setAssignTarget(null)}
                    className="text-[var(--ls-ink-secondary)] underline"
                  >
                    Cancel
                  </button>
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-4">
                  <select
                    required
                    value={assignConId}
                    onChange={(e) => setAssignConId(e.target.value)}
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 sm:col-span-2"
                  >
                    <option value="">-- Select Eligible Contractor --</option>
                    {woData.contractors
                      .filter((c) => c.department_id === assignTarget.department_id)
                      .map((c) => (
                        <option key={c.id} value={c.id} disabled={!c.is_eligible_for_assignment}>
                          {c.full_name} (Load {c.active_work_orders_count}/
                          {c.max_concurrent_work_orders} · {c.availability_status}
                          {!c.is_active ? ' · INACTIVE' : ''})
                        </option>
                      ))}
                  </select>
                  <input
                    type="date"
                    required
                    value={assignVisitDate}
                    onChange={(e) => setAssignVisitDate(e.target.value)}
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                  />
                  <div className="flex gap-1">
                    <input
                      type="time"
                      required
                      value={assignWinStart}
                      onChange={(e) => setAssignWinStart(e.target.value)}
                      className="w-1/2 rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                    />
                    <input
                      type="time"
                      required
                      value={assignWinEnd}
                      onChange={(e) => setAssignWinEnd(e.target.value)}
                      className="w-1/2 rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                    />
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <label className="font-medium text-[var(--ls-ink)]">Resolution Deadline:</label>
                  <input
                    type="datetime-local"
                    required
                    value={assignResDl}
                    onChange={(e) => setAssignResDl(e.target.value)}
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                  />
                  <button
                    type="submit"
                    disabled={busy || !assignConId}
                    className="rounded bg-[var(--ls-brand)] px-3.5 py-1.5 font-medium text-[var(--ls-on-brand)] disabled:opacity-50"
                  >
                    Confirm Assignment &amp; Sync Schedule
                  </button>
                </div>
              </form>
            ) : null}

            {/* Inline Reassign Panel */}
            {reassignTarget ? (
              <form
                onSubmit={(e) => void handleReassignSubmit(e)}
                className="space-y-2 rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)]/50 p-4 text-xs"
              >
                <div className="flex items-center justify-between">
                  <p className="font-semibold text-[var(--ls-heading)]">
                    Reassign {reassignTarget.work_order_number} (Current:{' '}
                    {reassignTarget.contractor_name ?? 'Unassigned'})
                  </p>
                  <button
                    type="button"
                    onClick={() => setReassignTarget(null)}
                    className="text-[var(--ls-ink-secondary)] underline"
                  >
                    Cancel
                  </button>
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <select
                    required
                    value={reassignConId}
                    onChange={(e) => setReassignConId(e.target.value)}
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  >
                    <option value="">-- Select Replacement Contractor --</option>
                    {woData.contractors
                      .filter(
                        (c) =>
                          c.department_id === reassignTarget.department_id &&
                          c.id !== reassignTarget.contractor_contact_id,
                      )
                      .map((c) => (
                        <option key={c.id} value={c.id} disabled={!c.is_eligible_for_assignment}>
                          {c.full_name} (Load {c.active_work_orders_count}/
                          {c.max_concurrent_work_orders} · {c.availability_status})
                        </option>
                      ))}
                  </select>
                  <input
                    type="text"
                    required
                    minLength={5}
                    value={reassignReason}
                    onChange={(e) => setReassignReason(e.target.value)}
                    placeholder="Mandatory reason for reassignment (min 5 chars)..."
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  />
                </div>
                <button
                  type="submit"
                  disabled={busy || !reassignConId || reassignReason.trim().length < 5}
                  className="rounded-[var(--ls-radius-button)] bg-[var(--ls-amber-800)] px-3.5 py-1.5 font-medium text-white hover:opacity-90 disabled:opacity-50"
                >
                  Reassign Work Order
                </button>
              </form>
            ) : null}

            {/* Inline Status Transition Confirm */}
            {transitionTarget ? (
              <form
                onSubmit={(e) => void handleTransitionCommit(e)}
                className="flex flex-wrap items-center gap-2 rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface-subtle)] p-3 text-xs"
              >
                <span className="font-semibold text-[var(--ls-heading)]">
                  Transition {transitionTarget.wo.work_order_number} to{' '}
                  {transitionTarget.toStatus}:
                </span>
                <input
                  type="text"
                  required={
                    transitionTarget.toStatus === 'CANCELLED' ||
                    transitionTarget.toStatus === 'REJECTED'
                  }
                  value={transitionReason}
                  onChange={(e) => setTransitionReason(e.target.value)}
                  placeholder="Optional note (min 5 chars required for REJECTED/CANCELLED)"
                  className="flex-1 min-w-[220px] rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1"
                />
                <button
                  type="submit"
                  disabled={busy}
                  className="rounded bg-[var(--ls-brand)] px-3 py-1 font-medium text-[var(--ls-on-brand)]"
                >
                  Commit Transition
                </button>
                <button
                  type="button"
                  onClick={() => setTransitionTarget(null)}
                  className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1"
                >
                  Cancel
                </button>
              </form>
            ) : null}

            {/* Work Orders List (manual + live automated V4 tasks) */}
            {woData.work_orders.length === 0 && filteredV4Tasks.length === 0 ? (
              <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 text-center text-xs text-[var(--ls-muted)]">
                No work orders match your filters.
              </div>
            ) : (
              <div className="space-y-3">
                {filteredV4Tasks.map((vt) => (
                  <article
                    key={vt.id}
                    className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 shadow-xs"
                  >
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        {vt.tracking_ref ? (
                          <span className="font-mono text-xs font-semibold text-[var(--ls-ink)]">
                            {vt.tracking_ref}
                          </span>
                        ) : null}
                        <StatusBadge
                          label={vt.is_overdue ? `${vt.status} (OVERDUE)` : vt.status}
                          tone={workOrderTone(
                            vt.status === 'DISPATCHED' ? 'AWAITING_CONFIRMATION' : vt.status,
                            vt.is_overdue,
                          )}
                        />
                        {vt.priority ? (
                          <StatusBadge
                            label={vt.priority}
                            tone={
                              vt.priority === 'CRITICAL' || vt.priority === 'HIGH'
                                ? 'danger'
                                : 'info'
                            }
                          />
                        ) : null}
                      </div>
                      <h3 className="truncate text-sm font-medium text-[var(--ls-ink)]">
                        {vt.title.replace(/^Internal inspection & routing:\s*/i, '')}
                      </h3>
                      <p className="text-[11px] text-[var(--ls-muted)]">
                        {vt.department_name ?? 'Department'}
                        {vt.due_at ? ` · Due ${formatDateTime(vt.due_at)}` : ''}
                      </p>
                    </div>
                    {vt.tracking_ref ? (
                      <a
                        href={`/officer/grievances/${encodeURIComponent(vt.tracking_ref)}`}
                        className="shrink-0 rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
                      >
                        Open case
                      </a>
                    ) : null}
                  </article>
                ))}
                {woData.work_orders.map((wo) => (
                  <article
                    key={wo.id}
                    className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 shadow-xs space-y-3"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-xs font-semibold text-[var(--ls-ink)]">
                            {wo.work_order_number}
                          </span>
                          <span className="font-mono text-[11px] text-[var(--ls-ink-secondary)]">
                            {wo.tracking_ref}
                          </span>
                          <StatusBadge
                            label={wo.is_overdue && wo.status !== 'OVERDUE' ? `${wo.status} (OVERDUE)` : wo.status}
                            tone={workOrderTone(wo.status, wo.is_overdue)}
                          />
                          <StatusBadge
                            label={wo.priority}
                            tone={
                              wo.priority === 'CRITICAL' || wo.priority === 'HIGH'
                                ? 'danger'
                                : 'info'
                            }
                          />
                        </div>
                        <h3 className="mt-1 text-sm font-semibold text-[var(--ls-ink)]">
                          {wo.title}
                        </h3>
                        <p className="text-xs text-[var(--ls-muted)]">
                          {wo.department_name} · {wo.location_label}
                        </p>
                      </div>
                      <div className="text-right text-[11px] text-[var(--ls-ink-secondary)]">
                        <div>
                          Contractor:{' '}
                          <span className="font-medium text-[var(--ls-heading)]">
                            {wo.contractor_name ?? 'Unassigned'}
                          </span>
                        </div>
                        {wo.resolution_deadline ? (
                          <div className={wo.is_overdue ? 'font-semibold text-[var(--ls-state-danger-fg)]' : ''}>
                            Due: {formatDateTime(wo.resolution_deadline)}
                          </div>
                        ) : null}
                      </div>
                    </div>

                    <p className="rounded bg-[var(--ls-surface-subtle)] px-3 py-2 text-xs text-[var(--ls-ink)]">
                      <span className="font-medium">Instructions:</span> {wo.work_instructions}
                    </p>

                    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--ls-divider)] pt-2.5 text-xs">
                      <div className="flex flex-wrap items-center gap-2">
                        {wo.status === 'DRAFT' ||
                        wo.status === 'READY_FOR_ASSIGNMENT' ||
                        wo.status === 'REJECTED' ? (
                          <button
                            type="button"
                            onClick={() => {
                              setAssignTarget(wo)
                              setReassignTarget(null)
                            }}
                            className="rounded bg-[var(--ls-brand)] px-2.5 py-1 font-medium text-[var(--ls-on-brand)]"
                          >
                            Assign Contractor
                          </button>
                        ) : null}

                        {wo.allowed_next_statuses.includes('REASSIGNED') ? (
                          <button
                            type="button"
                            onClick={() => {
                              setReassignTarget(wo)
                              setAssignTarget(null)
                            }}
                            className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-2.5 py-1 font-medium text-[var(--ls-state-warning-fg)]"
                          >
                            Reassign
                          </button>
                        ) : null}

                        {wo.allowed_next_statuses
                          .filter((st) => st !== 'REASSIGNED')
                          .map((nextSt) => (
                            <button
                              key={nextSt}
                              type="button"
                              onClick={() => {
                                setTransitionTarget({ wo, toStatus: nextSt })
                                setTransitionReason('')
                              }}
                              className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 font-medium text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-subtle)]"
                            >
                              → {nextSt}
                            </button>
                          ))}
                      </div>

                      <div className="flex items-center gap-3">
                        <button
                          type="button"
                          onClick={() => setDetailWorkOrder(wo)}
                          className="font-medium text-[var(--ls-ink)] underline"
                        >
                          Details &amp; Events
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedTimelineId((cur) => (cur === wo.id ? null : wo.id))
                          }
                          className="text-[var(--ls-ink)] underline"
                        >
                          {expandedTimelineId === wo.id
                            ? 'Hide Timeline'
                            : `Activity Timeline (${wo.history.length})`}
                        </button>
                      </div>
                    </div>

                    {expandedTimelineId === wo.id ? (
                      <div className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3 text-xs space-y-1.5">
                        <p className="font-semibold text-[var(--ls-heading)]">Work Order Activity Timeline</p>
                        {wo.history.map((ev) => (
                          <div key={ev.id} className="border-l-2 border-[var(--ls-border-strong)] pl-2.5">
                            <span className="font-mono text-[11px] text-[var(--ls-muted)]">
                              {formatDateTime(ev.created_at)}
                            </span>{' '}
                            · <span className="font-semibold">{ev.event_type}</span>{' '}
                            {ev.from_status || ev.to_status
                              ? `(${ev.from_status ?? '—'} → ${ev.to_status ?? '—'})`
                              : ''}
                            {ev.new_contractor_name
                              ? ` · Contractor: ${ev.previous_contractor_name ? `${ev.previous_contractor_name} → ` : ''}${ev.new_contractor_name}`
                              : ''}
                            {ev.reason ? (
                              <span className="block text-[var(--ls-ink-secondary)]">{ev.reason}</span>
                            ) : null}
                          </div>
                        ))}
                      </div>
                    ) : null}
                  </article>
                ))}
              </div>
            )}
          </div>
        ) : null}

        {/* TAB: DISCOVERY & MAP */}
        {activeTab === 'discovery' ? (
          <ContractorDiscoveryPanel
            eligibleGrievances={woData?.eligible_grievances ?? []}
            workOrders={woData?.work_orders ?? []}
            onSelectForAssignment={(cand: ContractorDiscoveryCandidate, gRef: string) => {
              const existingWo = woData?.work_orders.find(
                (w) =>
                  w.tracking_ref === gRef &&
                  (w.status === 'DRAFT' ||
                    w.status === 'READY_FOR_ASSIGNMENT' ||
                    w.status === 'REJECTED' ||
                    w.status === 'ON_HOLD'),
              )
              if (existingWo) {
                setAssignTarget(existingWo)
                setAssignConId(cand.contractor.id)
              } else {
                setShowCreateWo(true)
                setWoGrievanceRef(gRef)
                setWoContractorId(cand.contractor.id)
              }
              setActiveTab('work_orders')
              setNotice({
                kind: 'success',
                text: `Selected verified candidate '${cand.contractor.full_name}' for ${gRef}. Confirm assignment details to persist.`,
              })
            }}
          />
        ) : null}

        {/* TAB 2: CONTRACTOR DIRECTORY */}
        {activeTab === 'contractors' && dirData ? (
          <div className="space-y-4">
            <section className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 shadow-xs">
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="search"
                  aria-label="Search contractors"
                  value={dirSearch}
                  onChange={(e) => setDirSearch(e.target.value)}
                  placeholder="Search contractor name, team, ward..."
                  className="w-64 rounded border border-[var(--ls-border)] px-2.5 py-1.5 text-xs"
                />
                <select
                  aria-label="Filter by availability"
                  value={dirAvailFilter}
                  onChange={(e) => setDirAvailFilter(e.target.value)}
                  className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
                >
                  <option value="">All Availability</option>
                  {['AVAILABLE', 'BUSY', 'ON_LEAVE', 'UNAVAILABLE'].map((av) => (
                    <option key={av} value={av}>
                      {av}
                    </option>
                  ))}
                </select>
                <label className="inline-flex items-center gap-1.5 text-xs">
                  <input
                    type="checkbox"
                    checked={dirIncludeInactive}
                    onChange={(e) => setDirIncludeInactive(e.target.checked)}
                  />
                  Show inactive
                </label>
              </div>
              <button
                type="button"
                onClick={() => setShowAddContractor((v) => !v)}
                className="rounded bg-[var(--ls-brand)] px-3.5 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
              >
                {showAddContractor ? 'Close Form' : '+ Add Contractor'}
              </button>
            </section>

            {showAddContractor ? (
              <form
                onSubmit={(e) => void handleAddContractor(e)}
                className="space-y-3 rounded-lg border border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)]/40 p-4 text-xs"
              >
                <h2 className="text-sm font-semibold text-[var(--ls-heading)]">
                  Register Contractor / Field Worker
                </h2>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <select
                    required
                    value={newConDeptId}
                    onChange={(e) => setNewConDeptId(e.target.value)}
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  >
                    {dirData.departments.map((d) => (
                      <option key={d.department_id} value={d.department_id}>
                        {d.department_name}
                      </option>
                    ))}
                  </select>
                  <input
                    type="text"
                    required
                    value={newConName}
                    onChange={(e) => setNewConName(e.target.value)}
                    placeholder="Full name / Contractor unit *"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  />
                  <input
                    type="email"
                    value={newConEmail}
                    onChange={(e) => setNewConEmail(e.target.value)}
                    placeholder="Contact email"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  />
                  <input
                    type="text"
                    value={newConPhone}
                    onChange={(e) => setNewConPhone(e.target.value)}
                    placeholder="Phone (+91...)"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  />
                  <input
                    type="text"
                    value={newConDesignation}
                    onChange={(e) => setNewConDesignation(e.target.value)}
                    placeholder="Designation / Role"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  />
                  <input
                    type="text"
                    value={newConTeam}
                    onChange={(e) => setNewConTeam(e.target.value)}
                    placeholder="Field team / Unit"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  />
                  <input
                    type="text"
                    value={newConZone}
                    onChange={(e) => setNewConZone(e.target.value)}
                    placeholder="Ward / Zone"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  />
                  <input
                    type="text"
                    value={newConSkills}
                    onChange={(e) => setNewConSkills(e.target.value)}
                    placeholder="Skills (comma-separated)"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  />
                  <input
                    type="text"
                    value={newConOrg}
                    onChange={(e) => setNewConOrg(e.target.value)}
                    placeholder="Organization / Agency name"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  />
                  <input
                    type="text"
                    value={newConServiceAreas}
                    onChange={(e) => setNewConServiceAreas(e.target.value)}
                    placeholder="Service areas (comma-separated)"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  />
                  <select
                    aria-label="Verification status"
                    value={newConVer}
                    onChange={(e) =>
                      setNewConVer(e.target.value as ContractorVerificationStatus)
                    }
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  >
                    {['VERIFIED', 'PENDING', 'UNVERIFIED', 'REJECTED'].map((vs) => (
                      <option key={vs} value={vs}>
                        Verification: {vs}
                      </option>
                    ))}
                  </select>
                  <input
                    type="number"
                    step="0.0001"
                    value={newConLat}
                    onChange={(e) => setNewConLat(e.target.value)}
                    placeholder="Base Latitude (optional)"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  />
                  <input
                    type="number"
                    step="0.0001"
                    value={newConLon}
                    onChange={(e) => setNewConLon(e.target.value)}
                    placeholder="Base Longitude (optional)"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  />
                  <input
                    type="number"
                    step="0.5"
                    min={0.5}
                    max={500}
                    value={newConRadiusKm}
                    onChange={(e) => setNewConRadiusKm(e.target.value)}
                    placeholder="Coverage radius km (optional)"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                  />
                  <div className="flex gap-2">
                    <select
                      value={newConAvail}
                      onChange={(e) =>
                        setNewConAvail(e.target.value as ContractorAvailabilityStatus)
                      }
                      className="w-1/2 rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                    >
                      {['AVAILABLE', 'BUSY', 'ON_LEAVE', 'UNAVAILABLE'].map((av) => (
                        <option key={av} value={av}>
                          {av}
                        </option>
                      ))}
                    </select>
                    <input
                      type="number"
                      min={1}
                      max={100}
                      value={newConMaxJobs}
                      onChange={(e) => setNewConMaxJobs(Number(e.target.value) || 5)}
                      title="Max Concurrent Work Orders"
                      className="w-1/2 rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                    />
                  </div>
                </div>
                <button
                  type="submit"
                  disabled={busy || !newConName.trim()}
                  className="rounded bg-[var(--ls-brand)] px-4 py-1.5 font-medium text-[var(--ls-on-brand)] disabled:opacity-50"
                >
                  Save Contractor
                </button>
              </form>
            ) : null}

            {editContractor ? (
              <form
                onSubmit={(e) => void handleSaveEditContractor(e)}
                className="space-y-2 rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)]/50 p-4 text-xs"
              >
                <div className="flex items-center justify-between">
                  <p className="font-semibold text-[var(--ls-heading)]">
                    Edit Contractor: {editContractor.full_name}
                  </p>
                  <button
                    type="button"
                    onClick={() => setEditContractor(null)}
                    className="underline"
                  >
                    Cancel
                  </button>
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-6">
                  <select
                    value={editConAvail}
                    onChange={(e) => setEditConAvail(e.target.value as ContractorAvailabilityStatus)}
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                  >
                    {['AVAILABLE', 'BUSY', 'ON_LEAVE', 'UNAVAILABLE'].map((av) => (
                      <option key={av} value={av}>
                        {av}
                      </option>
                    ))}
                  </select>
                  <select
                    value={editConVer}
                    onChange={(e) => setEditConVer(e.target.value as ContractorVerificationStatus)}
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                  >
                    {['VERIFIED', 'PENDING', 'UNVERIFIED', 'REJECTED'].map((vs) => (
                      <option key={vs} value={vs}>
                        {vs}
                      </option>
                    ))}
                  </select>
                  <input
                    type="text"
                    value={editConZone}
                    onChange={(e) => setEditConZone(e.target.value)}
                    placeholder="Zone / Ward"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                  />
                  <input
                    type="text"
                    value={editConPhone}
                    onChange={(e) => setEditConPhone(e.target.value)}
                    placeholder="Phone (+91...)"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                  />
                  <input
                    type="text"
                    value={editConSkills}
                    onChange={(e) => setEditConSkills(e.target.value)}
                    placeholder="Skills (comma-separated)"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                  />
                  <input
                    type="text"
                    value={editConServiceAreas}
                    onChange={(e) => setEditConServiceAreas(e.target.value)}
                    placeholder="Service areas (comma-separated)"
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                  />
                  <input
                    type="number"
                    min={1}
                    max={100}
                    value={editConMaxJobs}
                    onChange={(e) => setEditConMaxJobs(Number(e.target.value) || 5)}
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5"
                  />
                </div>
                <button
                  type="submit"
                  disabled={busy}
                  className="rounded bg-[var(--ls-brand)] px-3.5 py-1.5 font-medium text-[var(--ls-on-brand)]"
                >
                  Save Changes
                </button>
              </form>
            ) : null}

            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              {dirData.contractors.map((c) => (
                <article
                  key={c.id}
                  className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 shadow-xs space-y-2"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <h3 className="truncate text-sm font-semibold text-[var(--ls-ink)]">
                        {c.full_name}
                      </h3>
                      <p className="truncate text-xs text-[var(--ls-muted)]">
                        {c.field_team || c.department_name}
                        {c.zone_or_ward ? ` · ${c.zone_or_ward}` : ''}
                      </p>
                    </div>
                    <StatusBadge
                      label={c.is_active ? c.availability_status : 'INACTIVE'}
                      tone={availabilityTone(c.availability_status, c.is_active)}
                    />
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-xs text-[var(--ls-ink-secondary)]">
                    <span className="truncate">{c.email ?? '—'}</span>
                    <span className="font-mono text-[11px]">{c.whatsapp_phone ?? '—'}</span>
                  </div>

                  <div className="text-[11px]">
                    <div className="flex justify-between text-[var(--ls-ink-secondary)]">
                      <span>
                        Load {c.active_work_orders_count + c.active_assignments_count}/
                        {c.max_concurrent_work_orders}
                      </span>
                      <span className="font-mono">{c.capacity_utilization_pct}%</span>
                    </div>
                    <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-[var(--ls-surface-subtle)]">
                      <div
                        className={`h-full ${
                          c.is_over_capacity ? 'bg-[var(--ls-state-danger-fg)]' : 'bg-[var(--ls-brand)]'
                        }`}
                        style={{ width: `${Math.min(100, c.capacity_utilization_pct)}%` }}
                      />
                    </div>
                  </div>

                  {c.skills.length > 0 ? (
                    <div className="flex flex-wrap gap-1">
                      {c.skills.slice(0, 3).map((sk) => (
                        <span
                          key={sk}
                          className="rounded bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-[11px] text-[var(--ls-ink-secondary)]"
                        >
                          {sk}
                        </span>
                      ))}
                      {c.skills.length > 3 ? (
                        <span className="rounded bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-[11px] text-[var(--ls-muted)]">
                          +{c.skills.length - 3}
                        </span>
                      ) : null}
                    </div>
                  ) : null}

                  <div className="flex flex-wrap gap-2 border-t border-[var(--ls-divider)] pt-2 text-xs">
                    <button
                      type="button"
                      onClick={() => setDetailContractorId(c.id)}
                      className="rounded-[var(--ls-radius-button)] border border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] px-2.5 py-1 font-medium text-[var(--ls-state-info-fg)] hover:opacity-90"
                    >
                      Profile
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setEditContractor(c)
                        setEditConAvail(c.availability_status)
                        setEditConVer(c.verification_status ?? 'VERIFIED')
                        setEditConSkills(c.skills.join(', '))
                        setEditConServiceAreas((c.service_areas ?? []).join(', '))
                        setEditConMaxJobs(c.max_concurrent_work_orders)
                        setEditConZone(c.zone_or_ward ?? '')
                        setEditConPhone(c.whatsapp_phone ?? '')
                      }}
                      className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleToggleContractorActive(c)}
                      className={`rounded border px-2.5 py-1 font-medium ${
                        c.is_active
                          ? 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
                          : 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
                      }`}
                    >
                      {c.is_active ? 'Deactivate' : 'Activate'}
                    </button>
                  </div>
                </article>
              ))}
            </div>
          </div>
        ) : null}

        {/* TAB 3: PERFORMANCE & MONITORING */}
        {activeTab === 'performance' ? (
          <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 shadow-xs overflow-x-auto">
            <h2 className="mb-3 text-sm font-semibold text-[var(--ls-ink)]">
              Contractor performance
            </h2>
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-[var(--ls-border)] text-[11px] text-[var(--ls-ink-secondary)]">
                  <th className="py-2 pr-3">Contractor</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Assigned</th>
                  <th className="py-2 pr-3">Accepted</th>
                  <th className="py-2 pr-3">Rejected</th>
                  <th className="py-2 pr-3">Completed</th>
                  <th className="py-2 pr-3">Overdue</th>
                  <th className="py-2 pr-3">Avg Resolution</th>
                  <th className="py-2 pr-3">On-Time Rate</th>
                  <th className="py-2 pr-3">Reassign Freq</th>
                  <th className="py-2">Reliability Score</th>
                </tr>
              </thead>
              <tbody>
                {perfItems.map((row) => (
                  <tr key={row.contractor_id} className="border-b border-[var(--ls-divider)]">
                    <td className="py-2.5 pr-3">
                      <span className="font-medium text-[var(--ls-heading)]">{row.contractor_name}</span>
                      <span className="block text-[11px] text-[var(--ls-muted)]">
                        {row.department_name}
                      </span>
                    </td>
                    <td className="py-2.5 pr-3">
                      <StatusBadge
                        label={row.is_active ? row.availability_status : 'INACTIVE'}
                        tone={availabilityTone(row.availability_status, row.is_active)}
                      />
                    </td>
                    <td className="py-2.5 pr-3 font-mono">{row.total_assigned}</td>
                    <td className="py-2.5 pr-3 font-mono">{row.accepted_count}</td>
                    <td className="py-2.5 pr-3 font-mono">{row.rejected_count}</td>
                    <td className="py-2.5 pr-3 font-mono">{row.completed_count}</td>
                    <td className="py-2.5 pr-3 font-mono text-[var(--ls-state-danger-fg)]">{row.overdue_count}</td>
                    <td className="py-2.5 pr-3 font-mono">
                      {row.average_resolution_hours !== null
                        ? `${row.average_resolution_hours}h`
                        : '—'}
                    </td>
                    <td className="py-2.5 pr-3 font-mono">
                      {row.on_time_completion_rate_pct !== null
                        ? `${row.on_time_completion_rate_pct}%`
                        : '—'}
                    </td>
                    <td className="py-2.5 pr-3 font-mono">
                      {row.reassignment_frequency_pct !== null
                        ? `${row.reassignment_frequency_pct}%`
                        : '—'}
                    </td>
                    <td className="py-2.5">
                      {row.reliability_score !== null ? (
                        <StatusBadge
                          label={`${row.reliability_score}/100`}
                          tone={
                            row.reliability_score >= 80
                              ? 'success'
                              : row.reliability_score >= 55
                                ? 'warning'
                                : 'danger'
                          }
                        />
                      ) : (
                        <span className="text-[11px] text-[var(--ls-muted)]">Insufficient history</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        ) : null}

        <ContractorDetailDrawer
          contractorId={detailContractorId}
          onClose={() => setDetailContractorId(null)}
        />
        <WorkOrderDetailDrawer
          workOrder={detailWorkOrder}
          onClose={() => setDetailWorkOrder(null)}
          onUpdated={(updated) => {
            setDetailWorkOrder(updated)
            void loadAll()
          }}
        />
      </div>
    </WorkspaceShell>
  )
}

export const WorkOrdersManagementPage: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <WorkOrdersManagementContent />
    </LocaleProvider>
  </AccessibilityProvider>
)
