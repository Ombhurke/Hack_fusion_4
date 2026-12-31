import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ShieldCheck, UserPlus, UserRound, UsersRound } from 'lucide-react'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import {
  Button,
  ConfirmDialog,
  ContextualSelector,
  DataTable,
  Drawer,
  FormField,
  InlineNotice,
  Input,
  ModalDialog,
  SearchInput,
  Select,
  StatusBadge,
  Toolbar,
  type BadgeTone,
  type DataTableColumn,
} from '../../components/ui'
import {
  appointExistingOfficer,
  fetchAdminOptions,
  fetchAdminUnstaffedScopes,
  fetchAdminUserById,
  fetchAdminUsers,
  inviteAndAppointOfficer,
} from '../../services/adminApi'
import type {
  AdminDepartmentOption,
  AdminJurisdictionOption,
  AdminStaffAssignmentItem,
  AdminStaffRole,
  AdminUnstaffedScopesResponse,
  AdminUserDetailResponse,
  AdminUserListItem,
  AdminUserStatus,
} from '../../types/admin'
import { provisionStaffRole } from '../access-hierarchy/api'
import type { ProvisionAction } from '../access-hierarchy/types'
import { navigateSpa } from '../ai-support/tourEngine'
import { formatIstDisplay, parseIstDateTimeLocalToIso } from '../department-ai/istDateTime'
import { AdminAuthStateView } from './AdminAuthGate'
import { getAdminNavItems } from './adminNav'
import { useAdminSessionGate } from './useAdminSessionGate'

type PeopleViewTab = 'staff' | 'citizen' | 'admin'
type StaffRoleFilter = 'all' | 'officer' | 'dept_admin'
type StaffStatusFilter = 'all' | 'active' | 'expired' | 'inactive' | 'pending'
type DrawerLifecycleAction = 'add_assignment' | 'change_role' | 'end_assignment'

const PAGE_SIZE = 20
const ROLE_RANK: Record<AdminStaffRole, number> = {
  officer: 1,
  admin: 2,
}
const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

function getStaffRoleLabel(role: AdminStaffRole): string {
  switch (role) {
    case 'admin':
      return 'Dept Admin'
    default:
      return 'Officer'
  }
}

function getStatusBadgeTone(status: AdminUserStatus): BadgeTone {
  switch (status) {
    case 'Active':
      return 'success'
    case 'Pending':
    case 'Expired':
      return 'warning'
    default:
      return 'neutral'
  }
}

function getAssignmentTone(status: AdminStaffAssignmentItem['effective_status']): BadgeTone {
  switch (status) {
    case 'active':
      return 'success'
    case 'expired':
      return 'warning'
    default:
      return 'neutral'
  }
}

function getHumanAuditAction(action: 'ASSIGN' | 'REVOKE' | 'PROMOTE' | 'DEMOTE'): string {
  switch (action) {
    case 'ASSIGN':
      return 'Added assignment'
    case 'PROMOTE':
      return 'Promoted role'
    case 'DEMOTE':
      return 'Changed role (lower tier)'
    case 'REVOKE':
      return 'Ended assignment'
  }
}

function normalizeViewTab(raw?: string | null): PeopleViewTab {
  const key = (raw ?? '').trim().toLowerCase()
  if (key === 'citizen' || key === 'citizens') return 'citizen'
  if (key === 'admin' || key === 'admins' || key === 'platform_admins') return 'admin'
  return 'staff'
}

export interface AdminPeoplePageProps {
  initialView?: string | null
  selectedMemberKey?: string | null
  activeNavPath?: string
}

export const AdminPeoplePage: React.FC<AdminPeoplePageProps> = ({
  initialView = 'staff',
  selectedMemberKey = null,
  activeNavPath = '/admin/people',
}) => {
  const auth = useAdminSessionGate()

  const [users, setUsers] = useState<AdminUserListItem[]>([])
  const [totalUsersCount, setTotalUsersCount] = useState(0)
  const [departments, setDepartments] = useState<AdminDepartmentOption[]>([])
  const [jurisdictions, setJurisdictions] = useState<AdminJurisdictionOption[]>([])
  const [unstaffed, setUnstaffed] = useState<AdminUnstaffedScopesResponse | null>(null)
  const [showUnstaffedList, setShowUnstaffedList] = useState(false)

  const [viewTab, setViewTab] = useState<PeopleViewTab>(() => normalizeViewTab(initialView))
  const [staffRoleFilter, setStaffRoleFilter] = useState<StaffRoleFilter>('all')
  const [staffStatusFilter, setStaffStatusFilter] = useState<StaffStatusFilter>('all')
  const [departmentId, setDepartmentId] = useState(() => {
    if (typeof window === 'undefined') return ''
    return new URLSearchParams(window.location.search).get('department_id')?.trim() ?? ''
  })
  const [jurisdictionId, setJurisdictionId] = useState('')
  const [filtersExpanded, setFiltersExpanded] = useState(() => {
    if (typeof window === 'undefined') return false
    return Boolean(new URLSearchParams(window.location.search).get('department_id')?.trim())
  })
  const [searchInput, setSearchInput] = useState('')
  const [debouncedSearch, setDebouncedSearch] = useState('')
  const [offset, setOffset] = useState(0)

  const [loading, setLoading] = useState(false)
  const [isMobileDirectory, setIsMobileDirectory] = useState<boolean>(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
    return window.matchMedia('(max-width: 767px)').matches
  })

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const mq = window.matchMedia('(max-width: 767px)')
    const sync = () => setIsMobileDirectory(mq.matches)
    sync()
    if (typeof mq.addEventListener === 'function') {
      mq.addEventListener('change', sync)
      return () => mq.removeEventListener('change', sync)
    }
    return undefined
  }, [])

  const [pageError, setPageError] = useState<string | null>(null)
  const [optionsError, setOptionsError] = useState<string | null>(null)
  const [bannerMessage, setBannerMessage] = useState<string | null>(null)

  const directoryReqSeqRef = useRef(0)
  const directoryAbortRef = useRef<AbortController | null>(null)
  const memberReqSeqRef = useRef(0)
  const memberAbortRef = useRef<AbortController | null>(null)
  const pickerReqSeqRef = useRef(0)
  const modalSubmittingRef = useRef(false)
  const drawerSubmittingRef = useRef(false)

  // Member detail drawer (/admin/people/:memberKey)
  const [inspectedMember, setInspectedMember] = useState<AdminUserDetailResponse | null>(null)
  const [memberLookupLoading, setMemberLookupLoading] = useState(false)
  const [memberLookupError, setMemberLookupError] = useState<string | null>(null)

  // Drawer lifecycle form state (resets on member switch / action / role / department change)
  const [drawerAction, setDrawerAction] = useState<DrawerLifecycleAction>('add_assignment')
  const [drawerRole, setDrawerRole] = useState<AdminStaffRole | ''>('')
  const [drawerDeptId, setDrawerDeptId] = useState('')
  const [drawerJurId, setDrawerJurId] = useState('')
  const [drawerExpiresAtIst, setDrawerExpiresAtIst] = useState('')
  const [drawerReason, setDrawerReason] = useState('')
  const [drawerConfirmOpen, setDrawerConfirmOpen] = useState(false)
  const [drawerConfirmSnapshot, setDrawerConfirmSnapshot] = useState<{
    userId: string
    action: ProvisionAction
    role: AdminStaffRole
    departmentId: string
    jurisdictionId: string | null
    assignmentId: string | null
    expiresIso: string | null
    reason: string
    summary: string
  } | null>(null)
  const [drawerBusy, setDrawerBusy] = useState(false)
  const [drawerError, setDrawerError] = useState<string | null>(null)

  // Add Staff Member modal
  const [isModalOpen, setIsModalOpen] = useState(false)
  const [modalMode, setModalMode] = useState<'existing' | 'invite'>('existing')
  const [pickerSearch, setPickerSearch] = useState('')
  const [pickerQuery, setPickerQuery] = useState('')
  const [pickerUsers, setPickerUsers] = useState<AdminUserListItem[]>([])
  const [pickerLoading, setPickerLoading] = useState(false)
  const [pickerError, setPickerError] = useState<string | null>(null)
  const [selectedUserId, setSelectedUserId] = useState('')
  const [inviteEmail, setInviteEmail] = useState('')
  const [inviteDisplayName, setInviteDisplayName] = useState('')
  const [modalRole, setModalRole] = useState<AdminStaffRole | ''>('')
  const [selectedDeptCode, setSelectedDeptCode] = useState('')
  const [selectedJurCode, setSelectedJurCode] = useState('')
  const [modalExpiresAtIst, setModalExpiresAtIst] = useState('')
  const [modalReason, setModalReason] = useState('')
  const [modalReviewOpen, setModalReviewOpen] = useState(false)
  const [modalSubmitting, setModalSubmitting] = useState(false)
  const [modalError, setModalError] = useState<string | null>(null)

  const [prevInitialView, setPrevInitialView] = useState(initialView)
  if (prevInitialView !== initialView) {
    setPrevInitialView(initialView)
    setViewTab(normalizeViewTab(initialView))
  }

  const resetDrawerForm = useCallback(() => {
    setDrawerAction('add_assignment')
    setDrawerRole('')
    setDrawerDeptId('')
    setDrawerJurId('')
    setDrawerExpiresAtIst('')
    setDrawerReason('')
    setDrawerConfirmOpen(false)
    setDrawerConfirmSnapshot(null)
    setDrawerError(null)
  }, [])

  const resetModalForm = useCallback(() => {
    setModalMode('existing')
    setPickerSearch('')
    setPickerQuery('')
    setPickerUsers([])
    setPickerError(null)
    setSelectedUserId('')
    setInviteEmail('')
    setInviteDisplayName('')
    setModalRole('')
    setSelectedDeptCode('')
    setSelectedJurCode('')
    setModalExpiresAtIst('')
    setModalReason('')
    setModalReviewOpen(false)
    setModalError(null)
  }, [])

  useEffect(() => {
    if (auth.status !== 'authorized') return
    let active = true
    void fetchAdminOptions()
      .then((opts) => {
        if (!active) return
        setDepartments(opts.departments)
        setJurisdictions(opts.jurisdictions)
        setOptionsError(null)
      })
      .catch((err) => {
        if (!active) return
        setOptionsError(
          err instanceof Error ? err.message : 'Department and jurisdiction options unavailable.',
        )
      })
    return () => {
      active = false
    }
  }, [auth.status])

  const loadUnstaffedScopes = useCallback(async () => {
    if (auth.status !== 'authorized' || typeof fetchAdminUnstaffedScopes !== 'function') return
    try {
      const res = await fetchAdminUnstaffedScopes(25)
      if (res && typeof res.total === 'number') {
        setUnstaffed(res)
      }
    } catch {
      // Optional readiness indicator: omit silently if endpoint/migration unavailable
      setUnstaffed(null)
    }
  }, [auth.status])

  useEffect(() => {
    if (auth.status !== 'authorized') return
    const timer = window.setTimeout(() => {
      void loadUnstaffedScopes()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [auth.status, loadUnstaffedScopes])

  const effectiveUserTypeQuery = useMemo(() => {
    if (viewTab === 'staff') {
      return staffRoleFilter === 'all' ? 'staff' : staffRoleFilter
    }
    return viewTab
  }, [staffRoleFilter, viewTab])

  const loadDirectory = useCallback(async () => {
    if (auth.status !== 'authorized') return
    directoryAbortRef.current?.abort()
    const controller = new AbortController()
    directoryAbortRef.current = controller
    const reqSeq = ++directoryReqSeqRef.current
    setLoading(true)
    setPageError(null)
    try {
      const listRes = await fetchAdminUsers(
        {
          user_type: effectiveUserTypeQuery,
          officer_status: viewTab === 'staff' ? staffStatusFilter : 'all',
          department_id: departmentId || undefined,
          jurisdiction_id: jurisdictionId || undefined,
          search: debouncedSearch || undefined,
          limit: PAGE_SIZE,
          offset,
        },
        controller.signal,
      )
      if (directoryReqSeqRef.current !== reqSeq || controller.signal.aborted) return
      setUsers(listRes.items)
      setTotalUsersCount(listRes.total)
      setPageError(null)
    } catch (err) {
      if (directoryReqSeqRef.current !== reqSeq || controller.signal.aborted) return
      setUsers([])
      setTotalUsersCount(0)
      setPageError(err instanceof Error ? err.message : 'Unable to load directory.')
    } finally {
      if (directoryReqSeqRef.current === reqSeq && !controller.signal.aborted) {
        setLoading(false)
      }
    }
  }, [
    auth.status,
    debouncedSearch,
    departmentId,
    effectiveUserTypeQuery,
    jurisdictionId,
    offset,
    staffStatusFilter,
    viewTab,
  ])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadDirectory()
    }, 0)
    return () => {
      window.clearTimeout(timer)
      directoryAbortRef.current?.abort()
    }
  }, [loadDirectory])

  // Always fetch canonical direct member detail so all assignments, expiry, and audit history load
  // reliably even beyond 100 users (zero list-scan fallback).
  const loadMemberDetail = useCallback(
    async (memberId: string) => {
      if (auth.status !== 'authorized') return
      memberAbortRef.current?.abort()
      const controller = new AbortController()
      memberAbortRef.current = controller
      const reqSeq = ++memberReqSeqRef.current
      setMemberLookupLoading(true)
      setMemberLookupError(null)
      try {
        const detail = await fetchAdminUserById(memberId, controller.signal)
        if (memberReqSeqRef.current !== reqSeq || controller.signal.aborted) return
        setInspectedMember(detail)
      } catch (err) {
        if (memberReqSeqRef.current !== reqSeq || controller.signal.aborted) return
        setInspectedMember(null)
        setMemberLookupError(
          err instanceof Error ? err.message : 'Unable to load member details.',
        )
      } finally {
        if (memberReqSeqRef.current === reqSeq && !controller.signal.aborted) {
          setMemberLookupLoading(false)
        }
      }
    },
    [auth.status],
  )

  useEffect(() => {
    const timer = window.setTimeout(() => {
      resetDrawerForm()
      if (!selectedMemberKey || auth.status !== 'authorized') {
        memberAbortRef.current?.abort()
        setInspectedMember(null)
        setMemberLookupError(null)
        setMemberLookupLoading(false)
        return
      }
      void loadMemberDetail(selectedMemberKey)
    }, 0)
    return () => {
      window.clearTimeout(timer)
      memberAbortRef.current?.abort()
    }
  }, [auth.status, loadMemberDetail, resetDrawerForm, selectedMemberKey])

  // Debounced server-side user picker inside Add Staff Member dialog
  useEffect(() => {
    if (!isModalOpen || modalMode !== 'existing' || auth.status !== 'authorized') return
    let active = true
    const reqSeq = ++pickerReqSeqRef.current
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      if (!active) return
      setPickerLoading(true)
      setPickerError(null)
      void fetchAdminUsers(
        {
          user_type: 'all',
          search: pickerQuery.trim() || undefined,
          limit: 25,
          offset: 0,
        },
        controller.signal,
      )
        .then((res) => {
          if (!active || pickerReqSeqRef.current !== reqSeq || controller.signal.aborted) return
          // Exclude self from appointment picker
          setPickerUsers(res.items.filter((u) => u.user_id !== auth.userId))
        })
        .catch((err) => {
          if (!active || pickerReqSeqRef.current !== reqSeq || controller.signal.aborted) return
          setPickerError(
            err instanceof Error ? err.message : 'Unable to search registered accounts.',
          )
        })
        .finally(() => {
          if (active && pickerReqSeqRef.current === reqSeq && !controller.signal.aborted) {
            setPickerLoading(false)
          }
        })
    }, 0)
    return () => {
      active = false
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [auth.status, auth.userId, isModalOpen, modalMode, pickerQuery])

  const selectedPickerUser = useMemo(
    () => pickerUsers.find((u) => u.user_id === selectedUserId) ?? null,
    [pickerUsers, selectedUserId],
  )

  const selectedModalDept = useMemo(
    () => departments.find((d) => d.source_department_id === selectedDeptCode) ?? null,
    [departments, selectedDeptCode],
  )

  const modalAllowedJurisdictions = useMemo(() => {
    if (!selectedModalDept) return []
    const mapped = selectedModalDept.jurisdiction_ids
    if (Array.isArray(mapped) && mapped.length > 0) {
      const allowedSet = new Set(mapped)
      return jurisdictions.filter((j) => allowedSet.has(j.id))
    }
    return jurisdictions
  }, [jurisdictions, selectedModalDept])

  const selectedModalJur = useMemo(
    () => modalAllowedJurisdictions.find((j) => j.jurisdiction_code === selectedJurCode) ?? null,
    [modalAllowedJurisdictions, selectedJurCode],
  )

  const drawerSelectedDept = useMemo(
    () => departments.find((d) => d.id === drawerDeptId) ?? null,
    [departments, drawerDeptId],
  )

  const drawerAllowedJurisdictions = useMemo(() => {
    if (!drawerSelectedDept) return []
    const mapped = drawerSelectedDept.jurisdiction_ids
    if (Array.isArray(mapped) && mapped.length > 0) {
      const allowedSet = new Set(mapped)
      return jurisdictions.filter((j) => allowedSet.has(j.id))
    }
    return jurisdictions
  }, [drawerSelectedDept, jurisdictions])

  const parsedModalExpiry = useMemo(() => {
    if (!modalExpiresAtIst.trim()) return { iso: null as string | null, valid: true }
    const iso = parseIstDateTimeLocalToIso(modalExpiresAtIst)
    return { iso, valid: Boolean(iso) }
  }, [modalExpiresAtIst])

  const parsedDrawerExpiry = useMemo(() => {
    if (!drawerExpiresAtIst.trim()) return { iso: null as string | null, valid: true }
    const iso = parseIstDateTimeLocalToIso(drawerExpiresAtIst)
    return { iso, valid: Boolean(iso) }
  }, [drawerExpiresAtIst])

  const isInviteEmailValid = EMAIL_RE.test(inviteEmail.trim())
  const isModalSelfEmail =
    modalMode === 'invite' &&
    Boolean(auth.email) &&
    inviteEmail.trim().toLowerCase() === (auth.email ?? '').trim().toLowerCase()

  const modalValidationIssue = useMemo(() => {
    if (modalMode === 'existing') {
      if (!selectedUserId) return 'Select an existing registered user.'
      if (selectedUserId === auth.userId) return 'You cannot appoint yourself.'
    } else {
      if (!isInviteEmailValid) return 'Enter a valid email address.'
      if (isModalSelfEmail) return 'You cannot invite your own email account.'
    }
    if (!modalRole) return 'Select a staff role.'
    if (!selectedModalDept) return 'Select a target department.'
    if (modalRole === 'officer' && !selectedModalJur) {
      return 'Officer role requires a mapped jurisdiction.'
    }
    if (!parsedModalExpiry.valid) {
      return 'Expiration (IST) must be a valid future date and time.'
    }
    if (modalReason.trim().length > 0 && modalReason.trim().length < 3) {
      return 'Audit reason must be at least 3 characters.'
    }
    return null
  }, [
    auth.userId,
    isInviteEmailValid,
    isModalSelfEmail,
    modalMode,
    modalReason,
    modalRole,
    parsedModalExpiry.valid,
    selectedModalDept,
    selectedModalJur,
    selectedUserId,
  ])

  const openAddStaffModal = () => {
    resetModalForm()
    setIsModalOpen(true)
  }

  const handleCloseModal = () => {
    if (modalSubmittingRef.current) return
    setIsModalOpen(false)
    resetModalForm()
  }

  const handleProceedModalReview = (e: React.FormEvent) => {
    e.preventDefault()
    setModalError(null)
    if (modalValidationIssue) {
      setModalError(modalValidationIssue)
      return
    }
    if (parsedModalExpiry.iso && new Date(parsedModalExpiry.iso).getTime() <= Date.now()) {
      setModalError('Expiration (IST) must be in the future.')
      return
    }
    setModalReviewOpen(true)
  }

  const handleConfirmModalSubmit = async () => {
    if (modalSubmittingRef.current || modalValidationIssue || !modalRole || !selectedModalDept) {
      return
    }
    modalSubmittingRef.current = true
    setModalSubmitting(true)
    setModalError(null)
    setBannerMessage(null)
    try {
      if (modalMode === 'existing') {
        const res = await appointExistingOfficer({
          user_id: selectedUserId,
          source_department_id: selectedModalDept.source_department_id,
          jurisdiction_code: selectedModalJur?.jurisdiction_code ?? null,
          role: modalRole,
          expires_at: parsedModalExpiry.iso,
          reason: modalReason.trim() || null,
        })
        setBannerMessage(res.message)
      } else {
        const res = await inviteAndAppointOfficer({
          email: inviteEmail.trim(),
          display_name: inviteDisplayName.trim() || undefined,
          source_department_id: selectedModalDept.source_department_id,
          jurisdiction_code: selectedModalJur?.jurisdiction_code ?? null,
          role: modalRole,
          expires_at: parsedModalExpiry.iso,
          reason: modalReason.trim() || null,
        })
        setBannerMessage(
          `${res.message} Recipient activates access via the invited password setup link.`,
        )
      }
      setIsModalOpen(false)
      resetModalForm()
      await Promise.all([loadDirectory(), loadUnstaffedScopes()])
    } catch (err) {
      setModalReviewOpen(false)
      setModalError(err instanceof Error ? err.message : 'Unable to save staff assignment.')
    } finally {
      modalSubmittingRef.current = false
      setModalSubmitting(false)
    }
  }

  const computeProvisionAction = (
    member: AdminUserDetailResponse,
    targetDeptId: string,
    targetRole: AdminStaffRole,
    uiAction: DrawerLifecycleAction,
  ): ProvisionAction => {
    if (uiAction === 'end_assignment') return 'REVOKE'
    if (uiAction === 'add_assignment') return 'ASSIGN'
    const deptActive = (member.assignments ?? []).filter(
      (a) => a.department_id === targetDeptId && a.effective_status === 'active',
    )
    const maxRank = deptActive.reduce((max, a) => Math.max(max, ROLE_RANK[a.role]), 0)
    if (maxRank === 0) return 'ASSIGN'
    return ROLE_RANK[targetRole] > maxRank ? 'PROMOTE' : 'DEMOTE'
  }

  const handleRequestDrawerConfirm = (e: React.FormEvent) => {
    e.preventDefault()
    setDrawerError(null)
    if (!inspectedMember) return
    if (inspectedMember.user_id === auth.userId) {
      setDrawerError('You cannot modify your own staff assignments.')
      return
    }
    if (!drawerDeptId) {
      setDrawerError('Select a target department.')
      return
    }
    const resolvedRole: AdminStaffRole =
      drawerAction === 'end_assignment' ? (drawerRole || 'officer') : (drawerRole as AdminStaffRole)
    if (drawerAction !== 'end_assignment' && !drawerRole) {
      setDrawerError('Select a target staff role.')
      return
    }
    if (drawerAction !== 'end_assignment' && resolvedRole === 'officer' && !drawerJurId) {
      setDrawerError('Officer role assignment requires a mapped jurisdiction.')
      return
    }
    if (drawerAction !== 'end_assignment' && !parsedDrawerExpiry.valid) {
      setDrawerError('Expiration (IST) must be a valid future date and time.')
      return
    }
    if (
      drawerAction !== 'end_assignment' &&
      parsedDrawerExpiry.iso &&
      new Date(parsedDrawerExpiry.iso).getTime() <= Date.now()
    ) {
      setDrawerError('Expiration (IST) must be in the future.')
      return
    }
    if (drawerReason.trim().length < 3) {
      setDrawerError('Enter an audit reason (minimum 3 characters).')
      return
    }

    const mappedAction = computeProvisionAction(
      inspectedMember,
      drawerDeptId,
      resolvedRole,
      drawerAction,
    )
    const deptName =
      departments.find((d) => d.id === drawerDeptId)?.department_name || 'selected department'
    const jurName = drawerJurId
      ? jurisdictions.find((j) => j.id === drawerJurId)?.name || 'selected jurisdiction'
      : 'department-wide'
    const expiryText = parsedDrawerExpiry.iso
      ? ` Expires ${formatIstDisplay(parsedDrawerExpiry.iso)}.`
      : ''

    const summary =
      mappedAction === 'REVOKE'
        ? `Ends active staff assignment(s) for ${inspectedMember.display_name} in ${deptName}${drawerJurId ? ` (${jurName})` : ''}. The user account and assignments in other departments are preserved.`
        : mappedAction === 'ASSIGN'
          ? `Adds ${getStaffRoleLabel(resolvedRole)} assignment for ${inspectedMember.display_name} in ${deptName} (${jurName}).${expiryText}`
          : `Changes ${inspectedMember.display_name}'s role in ${deptName} to ${getStaffRoleLabel(resolvedRole)} (${jurName}) and deactivates superseded tier rows in that department.${expiryText}`

    const matchingActiveAssignments =
      mappedAction === 'REVOKE'
        ? (inspectedMember.assignments ?? []).filter(
            (a) =>
              a.effective_status === 'active' &&
              a.department_id === drawerDeptId &&
              (!drawerJurId || (a.jurisdiction_id ?? '') === drawerJurId),
          )
        : []
    const matchedAssignmentId =
      matchingActiveAssignments.length === 1
        ? matchingActiveAssignments[0].id
        : null

    setDrawerConfirmSnapshot({
      userId: inspectedMember.user_id,
      action: mappedAction,
      role: resolvedRole,
      departmentId: drawerDeptId,
      jurisdictionId: drawerJurId || null,
      assignmentId: matchedAssignmentId,
      expiresIso: drawerAction === 'end_assignment' ? null : parsedDrawerExpiry.iso,
      reason: drawerReason.trim(),
      summary,
    })
    setDrawerConfirmOpen(true)
  }

  const handleConfirmDrawerAction = async () => {
    if (drawerSubmittingRef.current || !drawerConfirmSnapshot || !inspectedMember) return
    if (drawerConfirmSnapshot.userId !== inspectedMember.user_id) {
      setDrawerConfirmOpen(false)
      setDrawerConfirmSnapshot(null)
      setDrawerError('Target member changed; please review the action again.')
      return
    }
    drawerSubmittingRef.current = true
    setDrawerBusy(true)
    setDrawerError(null)
    setBannerMessage(null)
    const snap = drawerConfirmSnapshot
    try {
      await provisionStaffRole({
        target_user_id: snap.userId,
        assigned_role: snap.role,
        department_id: snap.departmentId,
        jurisdiction_id: snap.jurisdictionId,
        assignment_id: snap.assignmentId,
        action: snap.action,
        expires_at: snap.expiresIso,
        reason: snap.reason,
      })
      setDrawerConfirmOpen(false)
      setDrawerConfirmSnapshot(null)
      setDrawerReason('')
      setDrawerExpiresAtIst('')
      setBannerMessage(
        snap.action === 'REVOKE'
          ? `Ended staff assignment for ${inspectedMember.display_name}.`
          : `Updated staff assignment for ${inspectedMember.display_name} (${getStaffRoleLabel(snap.role)}).`,
      )
      await Promise.all([
        loadMemberDetail(snap.userId),
        loadDirectory(),
        loadUnstaffedScopes(),
      ])
    } catch (err) {
      setDrawerConfirmOpen(false)
      setDrawerConfirmSnapshot(null)
      setDrawerError(err instanceof Error ? err.message : 'Unable to apply staff change.')
    } finally {
      drawerSubmittingRef.current = false
      setDrawerBusy(false)
    }
  }

  const startEndAssignmentFromRow = (assignment: AdminStaffAssignmentItem) => {
    setDrawerConfirmOpen(false)
    setDrawerConfirmSnapshot(null)
    setDrawerError(null)
    setDrawerAction('end_assignment')
    setDrawerRole(assignment.role)
    setDrawerDeptId(assignment.department_id)
    setDrawerJurId(assignment.jurisdiction_id ?? '')
    setDrawerExpiresAtIst('')
  }

  const activeFilterCount =
    (departmentId ? 1 : 0) +
    (jurisdictionId ? 1 : 0) +
    (viewTab === 'staff' && staffRoleFilter !== 'all' ? 1 : 0) +
    (viewTab === 'staff' && staffStatusFilter !== 'all' ? 1 : 0)

  const renderRoleBadges = (u: AdminUserListItem) => {
    const badges: Array<{ label: string; tone: BadgeTone }> = []
    if (u.is_platform_admin || u.user_type === 'Admin') {
      badges.push({ label: 'Platform Admin', tone: 'info' })
    }
    const roles = u.staff_roles ?? []
    if (roles.length > 0) {
      for (const r of roles) {
        badges.push({ label: getStaffRoleLabel(r), tone: r === 'admin' ? 'info' : 'neutral' })
      }
    } else if (u.user_type === 'Officer') {
      badges.push({ label: 'Officer', tone: 'neutral' })
    }
    if (badges.length === 0) {
      badges.push({ label: 'Citizen', tone: 'neutral' })
    }
    return (
      <div className="flex flex-wrap gap-1">
        {badges.map((b) => (
          <StatusBadge key={b.label} label={b.label} tone={b.tone} />
        ))}
      </div>
    )
  }

  const formatAssignedDepartments = (u: AdminUserListItem): string => {
    const depts =
      u.assigned_departments && u.assigned_departments.length > 0
        ? u.assigned_departments
        : u.department_name
          ? [u.department_name]
          : []
    if (depts.length === 0) return '—'
    if (depts.length <= 2) return depts.join(', ')
    return `${depts[0]}, ${depts[1]} +${depts.length - 2}`
  }

  if (auth.status !== 'authorized') {
    return <AdminAuthStateView auth={auth} />
  }

  const columns: DataTableColumn<AdminUserListItem>[] = [
    {
      id: 'identity',
      header: 'Identity',
      renderCell: (u) => (
        <div className="min-w-[180px]">
          <div className="font-medium text-[var(--ls-ink)]">{u.display_name}</div>
          <div className="text-[11px] text-[var(--ls-muted)]">{u.email}</div>
        </div>
      ),
    },
    {
      id: 'roles',
      header: 'Roles',
      renderCell: (u) => renderRoleBadges(u),
    },
    {
      id: 'departments',
      header: 'Assigned departments',
      renderCell: (u) => (
        <span className="text-xs text-[var(--ls-ink)]">{formatAssignedDepartments(u)}</span>
      ),
    },
    {
      id: 'status',
      header: 'Status',
      renderCell: (u) => <StatusBadge label={u.status} tone={getStatusBadgeTone(u.status)} />,
    },
  ]

  const totalPages = Math.max(1, Math.ceil(totalUsersCount / PAGE_SIZE))
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1
  const showingFrom = totalUsersCount === 0 ? 0 : offset + 1
  const showingTo = Math.min(offset + PAGE_SIZE, totalUsersCount)

  return (
    <WorkspaceShell
      workspaceLabel="LokSuno Administration"
      navAriaLabel="Administration navigation"
      navItems={getAdminNavItems(activeNavPath)}
      title="People"
      subtitle="Manage staff roles, department assignments, and platform access."
      headerAction={
        <Button
          variant="primary"
          size="sm"
          aria-label="+ Add Staff Member"
          leadingIcon={<UserPlus className="h-3.5 w-3.5" strokeWidth={1.75} />}
          onClick={openAddStaffModal}
        >
          Add Staff Member
        </Button>
      }
      userLabel={auth.email}
      onSignOut={() => void auth.signOutToLogin()}
      showEmergencyCall={false}
    >
      <div className="space-y-4">
        {bannerMessage && (
          <InlineNotice
            tone="success"
            description={bannerMessage}
            onDismiss={() => setBannerMessage(null)}
          />
        )}

        {(pageError || optionsError) && (
          <InlineNotice
            tone="danger"
            description={[pageError, optionsError].filter(Boolean).join(' · ')}
            actionLabel={pageError ? 'Retry' : undefined}
            onAction={pageError ? () => void loadDirectory() : undefined}
          />
        )}

        <div className="flex flex-wrap items-center justify-between gap-3">
          <ContextualSelector
            label="People views"
            mode="segmented"
            value={viewTab}
            onChange={(next) => {
              const normalized = next as PeopleViewTab
              setViewTab(normalized)
              setOffset(0)
              if (normalized !== 'staff') {
                setStaffRoleFilter('all')
                setStaffStatusFilter('all')
              }
            }}
            options={[
              { value: 'staff', label: 'Staff', icon: <UsersRound className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /> },
              { value: 'citizen', label: 'Citizens', icon: <UserRound className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /> },
              { value: 'admin', label: 'Platform Admins', icon: <ShieldCheck className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /> },
            ]}
          />

          {unstaffed && unstaffed.total > 0 && (
            <button
              type="button"
              onClick={() => setShowUnstaffedList((prev) => !prev)}
              className="rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-hover)]"
            >
              <span className="ls-tabular">{unstaffed.total}</span> unstaffed department{' '}
              {unstaffed.total === 1 ? 'scope' : 'scopes'}
            </button>
          )}
        </div>

        {showUnstaffedList && unstaffed && unstaffed.items.length > 0 && (
          <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 text-xs">
            <div className="flex items-center justify-between gap-2 pb-2">
              <span className="font-medium text-[var(--ls-ink)]">
                Department and jurisdiction scopes with no active staff
              </span>
              <button
                type="button"
                onClick={() => setShowUnstaffedList(false)}
                className="text-[11px] text-[var(--ls-muted)] underline hover:text-[var(--ls-ink)]"
              >
                Hide
              </button>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {unstaffed.items.slice(0, 18).map((s) => (
                <span
                  key={`${s.department_id}-${s.jurisdiction_id}`}
                  className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-[11px] text-[var(--ls-ink)]"
                >
                  {s.department_name} · {s.jurisdiction_name}
                </span>
              ))}
              {unstaffed.total > 18 && (
                <span className="self-center text-[11px] text-[var(--ls-muted)]">
                  +{unstaffed.total - 18} more
                </span>
              )}
            </div>
          </div>
        )}

        <div className="overflow-hidden rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)]">
          <Toolbar
            leading={
              <SearchInput
                ariaLabel="Search users by name or email"
                placeholder="Search name or email"
                value={searchInput}
                onChange={(next) => {
                  setSearchInput(next)
                  setOffset(0)
                }}
                onDebouncedChange={(debounced) => {
                  setDebouncedSearch(debounced.trim())
                  setOffset(0)
                }}
                debounceMs={220}
                loading={loading}
                className="min-w-[220px] max-w-sm"
              />
            }
            actions={
              <Button
                variant="secondary"
                size="sm"
                aria-expanded={filtersExpanded}
                onClick={() => setFiltersExpanded((prev) => !prev)}
              >
                Filters{activeFilterCount > 0 ? ` (${activeFilterCount})` : ''}
              </Button>
            }
          />

          {filtersExpanded && (
            <div className="grid grid-cols-1 gap-3 border-t border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-4 py-3 sm:grid-cols-2 lg:grid-cols-4">
              {viewTab === 'staff' && (
                <>
                  <Select
                    aria-label="Filter by staff role"
                    value={staffRoleFilter}
                    onChange={(e) => {
                      setStaffRoleFilter(e.target.value as StaffRoleFilter)
                      setOffset(0)
                    }}
                  >
                    <option value="all">All staff roles</option>
                    <option value="officer">Officers</option>
                    <option value="dept_admin">Department admins</option>
                  </Select>

                  <Select
                    aria-label="Filter by staff status"
                    value={staffStatusFilter}
                    onChange={(e) => {
                      setStaffStatusFilter(e.target.value as StaffStatusFilter)
                      setOffset(0)
                    }}
                  >
                    <option value="all">All statuses</option>
                    <option value="active">Active</option>
                    <option value="expired">Expired</option>
                    <option value="inactive">Inactive</option>
                    <option value="pending">Pending invite</option>
                  </Select>
                </>
              )}

              <Select
                aria-label="Filter by department"
                value={departmentId}
                onChange={(e) => {
                  setDepartmentId(e.target.value)
                  setOffset(0)
                }}
              >
                <option value="">All departments</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.department_name}
                  </option>
                ))}
              </Select>

              <Select
                aria-label="Filter by jurisdiction"
                value={jurisdictionId}
                onChange={(e) => {
                  setJurisdictionId(e.target.value)
                  setOffset(0)
                }}
              >
                <option value="">All jurisdictions</option>
                {jurisdictions.map((j) => (
                  <option key={j.id} value={j.id}>
                    {j.name}
                  </option>
                ))}
              </Select>

              {activeFilterCount > 0 && (
                <div className="flex items-center sm:col-span-2 lg:col-span-4">
                  <button
                    type="button"
                    onClick={() => {
                      setStaffRoleFilter('all')
                      setStaffStatusFilter('all')
                      setDepartmentId('')
                      setJurisdictionId('')
                      setOffset(0)
                    }}
                    className="text-xs font-medium text-[var(--ls-muted)] underline hover:text-[var(--ls-ink)]"
                  >
                    Clear filters
                  </button>
                </div>
              )}
            </div>
          )}

          <div className="p-0">
            {isMobileDirectory ? (
              loading && users.length === 0 ? (
                <p className="p-6 text-center text-xs text-[var(--ls-muted)]">
                  Loading directory…
                </p>
              ) : users.length === 0 ? (
                <p className="p-6 text-center text-xs text-[var(--ls-muted)]">
                  No matching accounts. Adjust filters or search query.
                </p>
              ) : (
                <ul
                  aria-label="People directory mobile cards"
                  className="divide-y divide-[var(--ls-divider)]"
                >
                  {users.map((u) => (
                    <li key={u.user_id}>
                      <button
                        type="button"
                        onClick={() => navigateSpa(`/admin/people/${encodeURIComponent(u.user_id)}`)}
                        className="flex w-full flex-col gap-1.5 px-4 py-3 text-left transition-colors hover:bg-[var(--ls-hover)]"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-sm font-medium text-[var(--ls-ink)]">
                            {u.display_name}
                          </span>
                          <StatusBadge label={u.status} tone={getStatusBadgeTone(u.status)} />
                        </div>
                        <div className="break-all text-xs text-[var(--ls-muted)]">{u.email}</div>
                        <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                          {renderRoleBadges(u)}
                          <span className="text-[11px] text-[var(--ls-muted)]">
                            {formatAssignedDepartments(u)}
                          </span>
                        </div>
                      </button>
                    </li>
                  ))}
                </ul>
              )
            ) : (
              <DataTable<AdminUserListItem>
                ariaLabel="People directory"
                columns={columns}
                rows={users}
                getRowKey={(u) => u.user_id}
                selectedRowKey={selectedMemberKey}
                onRowActivate={(u) => navigateSpa(`/admin/people/${encodeURIComponent(u.user_id)}`)}
                loading={loading}
                loadingState={
                  <p className="p-6 text-center text-xs text-[var(--ls-muted)]">
                    Loading directory…
                  </p>
                }
                emptyState={
                  <p className="p-6 text-center text-xs text-[var(--ls-muted)]">
                    No matching accounts. Adjust filters or search query.
                  </p>
                }
              />
            )}
          </div>
        </div>

        {/* Pagination footer */}
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--ls-muted)]">
          <span className="ls-tabular">
            Showing {showingFrom}–{showingTo} of {totalUsersCount} (Page {currentPage} of{' '}
            {totalPages})
          </span>
          <div className="flex items-center gap-2">
            <Button
              variant="secondary"
              size="sm"
              disabled={offset === 0}
              onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
            >
              Previous
            </Button>
            <Button
              variant="secondary"
              size="sm"
              disabled={offset + PAGE_SIZE >= totalUsersCount}
              onClick={() => setOffset((o) => o + PAGE_SIZE)}
            >
              Next
            </Button>
          </div>
        </div>
      </div>

      {/* Member Detail & Staff Lifecycle Drawer */}
      <Drawer
        open={Boolean(selectedMemberKey)}
        onClose={() => navigateSpa('/admin/people')}
        title={inspectedMember ? inspectedMember.display_name : 'Member Details'}
        description={inspectedMember ? inspectedMember.email : undefined}
        size="md"
      >
        {memberLookupLoading ? (
          <p className="text-xs text-[var(--ls-muted)]">Loading member details…</p>
        ) : memberLookupError ? (
          <InlineNotice
            tone="danger"
            description={memberLookupError}
            actionLabel={selectedMemberKey ? 'Retry' : undefined}
            onAction={selectedMemberKey ? () => void loadMemberDetail(selectedMemberKey) : undefined}
          />
        ) : inspectedMember ? (
          <div className="space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-3 text-xs">
              <div className="space-y-1">
                <div className="text-[11px] text-[var(--ls-muted)]">Effective roles</div>
                {renderRoleBadges(inspectedMember)}
              </div>
              <div className="space-y-1 text-right">
                <div className="text-[11px] text-[var(--ls-muted)]">Status</div>
                <StatusBadge
                  label={inspectedMember.status}
                  tone={getStatusBadgeTone(inspectedMember.status)}
                />
              </div>
            </div>

            {(inspectedMember.is_platform_admin || inspectedMember.user_type === 'Admin') && (
              <InlineNotice
                tone="info"
                description="Platform administrator membership authorizes governance and configuration only. Operational grievance case access requires a separate active departmental staff assignment."
              />
            )}

            {inspectedMember.status === 'Pending' && (
              <InlineNotice
                tone="warning"
                description="This invitation is awaiting email password setup by the recipient. Resend and cancel actions are not supported in the app; duplicate invitations are blocked server-side."
              />
            )}

            {/* All Staff Assignments */}
            <div className="space-y-2 border-t border-[var(--ls-divider)] pt-4">
              <h3 className="text-sm font-medium text-[var(--ls-ink)]">Staff assignments</h3>
              {(inspectedMember.assignments ?? []).length === 0 ? (
                <p className="text-xs text-[var(--ls-muted)]">
                  No department or jurisdiction assignments recorded.
                </p>
              ) : (
                <ul className="divide-y divide-[var(--ls-divider)] rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)]">
                  {(inspectedMember.assignments ?? []).map((a) => (
                    <li
                      key={a.id}
                      className="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5 text-xs"
                    >
                      <div className="space-y-0.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-medium text-[var(--ls-ink)]">
                            {a.department_name}
                          </span>
                          <StatusBadge label={getStaffRoleLabel(a.role)} tone="neutral" />
                          <StatusBadge
                            label={a.effective_status}
                            tone={getAssignmentTone(a.effective_status)}
                          />
                        </div>
                        <div className="text-[11px] text-[var(--ls-muted)]">
                          {a.jurisdiction_name || 'Department-wide'}
                          {a.expires_at ? ` · Expires ${formatIstDisplay(a.expires_at)}` : ''}
                        </div>
                      </div>
                      {a.effective_status === 'active' &&
                        inspectedMember.user_id !== auth.userId && (
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => startEndAssignmentFromRow(a)}
                          >
                            End assignment
                          </Button>
                        )}
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {/* Contextual Lifecycle Actions */}
            <div className="border-t border-[var(--ls-divider)] pt-4">
              <h3 className="text-sm font-medium text-[var(--ls-ink)]">Manage access</h3>
              <p className="mt-1 text-xs text-[var(--ls-muted)]">
                Add assignments, change roles, or end access per department. User accounts are never
                deleted here.
              </p>

              {inspectedMember.user_id === auth.userId ? (
                <div className="mt-3">
                  <InlineNotice
                    tone="warning"
                    description="You cannot modify your own role or escalate privileges."
                  />
                </div>
              ) : (
                <form className="mt-3 space-y-3" onSubmit={handleRequestDrawerConfirm}>
                  <FormField label="Action" htmlFor="drawer-lifecycle-action">
                    {({ id }) => (
                      <Select
                        id={id}
                        value={drawerAction}
                        onChange={(e) => {
                          setDrawerAction(e.target.value as DrawerLifecycleAction)
                          setDrawerRole('')
                          setDrawerJurId('')
                          setDrawerExpiresAtIst('')
                          setDrawerConfirmOpen(false)
                          setDrawerConfirmSnapshot(null)
                          setDrawerError(null)
                        }}
                      >
                        <option value="add_assignment">Add assignment</option>
                        <option value="change_role">Change role</option>
                        <option value="end_assignment">End assignment</option>
                      </Select>
                    )}
                  </FormField>

                  {drawerAction !== 'end_assignment' && (
                    <FormField label="Role" htmlFor="drawer-role" required>
                      {({ id }) => (
                        <Select
                          id={id}
                          value={drawerRole}
                          onChange={(e) => {
                            setDrawerRole(e.target.value as AdminStaffRole | '')
                            setDrawerJurId('')
                            setDrawerConfirmOpen(false)
                            setDrawerConfirmSnapshot(null)
                            setDrawerError(null)
                          }}
                          required
                        >
                          <option value="">Select role</option>
                          <option value="officer">Officer</option>
                          <option value="admin">Department Admin</option>
                        </Select>
                      )}
                    </FormField>
                  )}

                  <FormField label="Department" htmlFor="drawer-dept" required>
                    {({ id }) => (
                      <Select
                        id={id}
                        value={drawerDeptId}
                        onChange={(e) => {
                          setDrawerDeptId(e.target.value)
                          setDrawerJurId('')
                          setDrawerConfirmOpen(false)
                          setDrawerConfirmSnapshot(null)
                          setDrawerError(null)
                        }}
                        required
                      >
                        <option value="">Select department</option>
                        {departments.map((d) => (
                          <option key={d.id} value={d.id}>
                            {d.department_name}
                          </option>
                        ))}
                      </Select>
                    )}
                  </FormField>

                  <FormField
                    label={
                      drawerAction === 'end_assignment'
                        ? 'Jurisdiction (leave blank to end all scopes in department)'
                        : drawerRole === 'officer'
                          ? 'Jurisdiction'
                          : 'Jurisdiction (optional for department-wide)'
                    }
                    htmlFor="drawer-jur"
                    required={drawerAction !== 'end_assignment' && drawerRole === 'officer'}
                  >
                    {({ id }) => (
                      <Select
                        id={id}
                        value={drawerJurId}
                        disabled={!drawerDeptId}
                        onChange={(e) => {
                          setDrawerJurId(e.target.value)
                          setDrawerConfirmOpen(false)
                          setDrawerConfirmSnapshot(null)
                          setDrawerError(null)
                        }}
                        required={drawerAction !== 'end_assignment' && drawerRole === 'officer'}
                      >
                        <option value="">
                          {drawerAction === 'end_assignment'
                            ? 'All scopes in selected department'
                            : drawerRole === 'officer'
                              ? 'Select mapped jurisdiction'
                              : 'Department-wide'}
                        </option>
                        {drawerAllowedJurisdictions.map((j) => (
                          <option key={j.id} value={j.id}>
                            {j.name} ({j.jurisdiction_level})
                          </option>
                        ))}
                      </Select>
                    )}
                  </FormField>

                  {drawerAction !== 'end_assignment' && (
                    <FormField
                      label="Expiration (optional, IST)"
                      htmlFor="drawer-expiry"
                    >
                      {({ id }) => (
                        <Input
                          id={id}
                          type="datetime-local"
                          value={drawerExpiresAtIst}
                          onChange={(e) => {
                            setDrawerExpiresAtIst(e.target.value)
                            setDrawerConfirmOpen(false)
                            setDrawerConfirmSnapshot(null)
                            setDrawerError(null)
                          }}
                        />
                      )}
                    </FormField>
                  )}

                  <FormField label="Audit reason" htmlFor="drawer-reason" required>
                    {({ id }) => (
                      <Input
                        id={id}
                        type="text"
                        required
                        minLength={3}
                        value={drawerReason}
                        onChange={(e) => {
                          setDrawerReason(e.target.value)
                          setDrawerConfirmOpen(false)
                          setDrawerConfirmSnapshot(null)
                          setDrawerError(null)
                        }}
                        placeholder="State reason for this change"
                      />
                    )}
                  </FormField>

                  {drawerError && <InlineNotice tone="danger" description={drawerError} />}

                  <div className="flex justify-end pt-1">
                    <Button
                      type="submit"
                      variant={drawerAction === 'end_assignment' ? 'danger' : 'primary'}
                      size="sm"
                      disabled={drawerBusy}
                    >
                      Review change
                    </Button>
                  </div>
                </form>
              )}
            </div>

            {/* Audit History */}
            {(inspectedMember.audit_history ?? []).length > 0 && (
              <div className="space-y-2 border-t border-[var(--ls-divider)] pt-4">
                <h3 className="text-sm font-medium text-[var(--ls-ink)]">Recent access history</h3>
                <ul className="divide-y divide-[var(--ls-divider)] rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] text-xs">
                  {(inspectedMember.audit_history ?? []).slice(0, 10).map((item) => (
                    <li key={item.id} className="space-y-0.5 px-3 py-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-[var(--ls-ink)]">
                          {getHumanAuditAction(item.action)} · {getStaffRoleLabel(item.assigned_role)}
                        </span>
                        <span className="ls-tabular text-[11px] text-[var(--ls-muted)]">
                          {formatIstDisplay(item.created_at)}
                        </span>
                      </div>
                      <div className="text-[11px] text-[var(--ls-muted)]">{item.reason}</div>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        ) : null}
      </Drawer>

      <ConfirmDialog
        open={drawerConfirmOpen && Boolean(drawerConfirmSnapshot)}
        onClose={() => {
          if (drawerBusy) return
          setDrawerConfirmOpen(false)
          setDrawerConfirmSnapshot(null)
        }}
        onConfirm={() => void handleConfirmDrawerAction()}
        title="Confirm staff access change"
        description={drawerConfirmSnapshot?.summary ?? ''}
        confirmLabel={
          drawerBusy
            ? 'Applying…'
            : drawerConfirmSnapshot?.action === 'REVOKE'
              ? 'Confirm end assignment'
              : 'Confirm change'
        }
        confirmVariant={drawerConfirmSnapshot?.action === 'REVOKE' ? 'danger' : 'primary'}
        loading={drawerBusy}
      />

      {/* Add Staff Member Modal */}
      <ModalDialog
        open={isModalOpen}
        onClose={handleCloseModal}
        title="Add Staff Member"
        description="Assign an existing account or invite a new staff member by email."
        size="md"
      >
        {modalReviewOpen ? (
          <div className="space-y-4 text-xs">
            <div className="space-y-2 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-4">
              <div className="font-medium text-[var(--ls-ink)]">Review before saving</div>
              <dl className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                <div>
                  <dt className="text-[11px] text-[var(--ls-muted)]">Person</dt>
                  <dd className="font-medium text-[var(--ls-ink)]">
                    {modalMode === 'existing'
                      ? selectedPickerUser
                        ? `${selectedPickerUser.display_name} (${selectedPickerUser.email})`
                        : selectedUserId
                      : `${inviteDisplayName.trim() || inviteEmail.trim()} (${inviteEmail.trim()})`}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-[var(--ls-muted)]">Role</dt>
                  <dd className="font-medium text-[var(--ls-ink)]">
                    {modalRole ? getStaffRoleLabel(modalRole) : '—'}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-[var(--ls-muted)]">Department</dt>
                  <dd className="font-medium text-[var(--ls-ink)]">
                    {selectedModalDept?.department_name || '—'}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-[var(--ls-muted)]">Jurisdiction</dt>
                  <dd className="font-medium text-[var(--ls-ink)]">
                    {selectedModalJur ? selectedModalJur.name : 'Department-wide'}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-[var(--ls-muted)]">Expiration</dt>
                  <dd className="font-medium text-[var(--ls-ink)]">
                    {parsedModalExpiry.iso ? formatIstDisplay(parsedModalExpiry.iso) : 'No expiration'}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-[var(--ls-muted)]">Audit reason</dt>
                  <dd className="font-medium text-[var(--ls-ink)]">
                    {modalReason.trim() || 'Not specified'}
                  </dd>
                </div>
              </dl>
            </div>

            {modalError && <InlineNotice tone="danger" description={modalError} />}

            <div className="flex justify-end gap-2">
              <Button
                variant="secondary"
                size="sm"
                disabled={modalSubmitting}
                onClick={() => setModalReviewOpen(false)}
              >
                Back to edit
              </Button>
              <Button
                variant="primary"
                size="sm"
                disabled={modalSubmitting || Boolean(modalValidationIssue)}
                onClick={() => void handleConfirmModalSubmit()}
              >
                {modalSubmitting ? 'Saving…' : 'Confirm assignment'}
              </Button>
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-1.5 rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-1">
              <button
                type="button"
                onClick={() => {
                  setModalMode('existing')
                  setSelectedUserId('')
                  setModalRole('')
                  setSelectedDeptCode('')
                  setSelectedJurCode('')
                  setModalReviewOpen(false)
                  setModalError(null)
                }}
                className={`rounded py-1.5 text-xs font-medium transition-colors ${
                  modalMode === 'existing'
                    ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                    : 'text-[var(--ls-ink)] hover:bg-[var(--ls-surface)]'
                }`}
              >
                Existing user
              </button>
              <button
                type="button"
                onClick={() => {
                  setModalMode('invite')
                  setSelectedUserId('')
                  setModalRole('')
                  setSelectedDeptCode('')
                  setSelectedJurCode('')
                  setModalReviewOpen(false)
                  setModalError(null)
                }}
                className={`rounded py-1.5 text-xs font-medium transition-colors ${
                  modalMode === 'invite'
                    ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                    : 'text-[var(--ls-ink)] hover:bg-[var(--ls-surface)]'
                }`}
              >
                Invite by email
              </button>
            </div>

            <form className="space-y-3" onSubmit={handleProceedModalReview}>
              {modalMode === 'existing' ? (
                <div className="space-y-2.5">
                  <FormField label="Search accounts">
                    {() => (
                      <SearchInput
                        ariaLabel="Search accounts by name or email"
                        placeholder="Type name or email"
                        value={pickerSearch}
                        onChange={(next) => setPickerSearch(next)}
                        onDebouncedChange={(debounced) => setPickerQuery(debounced)}
                        debounceMs={220}
                        loading={pickerLoading}
                      />
                    )}
                  </FormField>

                  {pickerError && <InlineNotice tone="danger" description={pickerError} />}

                  <FormField label="Registered user" htmlFor="modal-existing-user" required>
                    {({ id }) => (
                      <Select
                        id={id}
                        value={selectedUserId}
                        onChange={(e) => {
                          setSelectedUserId(e.target.value)
                          setModalRole('')
                          setSelectedDeptCode('')
                          setSelectedJurCode('')
                          setModalReviewOpen(false)
                          setModalError(null)
                        }}
                        required
                      >
                        <option value="">Select a user</option>
                        {pickerUsers.map((u) => (
                          <option key={u.user_id} value={u.user_id}>
                            {u.display_name} ({u.email})
                          </option>
                        ))}
                      </Select>
                    )}
                  </FormField>
                </div>
              ) : (
                <div className="space-y-3">
                  <FormField label="Email address" htmlFor="modal-invite-email" required>
                    {({ id }) => (
                      <Input
                        id={id}
                        type="email"
                        required
                        value={inviteEmail}
                        onChange={(e) => {
                          setInviteEmail(e.target.value)
                          setModalReviewOpen(false)
                          setModalError(null)
                        }}
                        placeholder="name@department.gov.in"
                      />
                    )}
                  </FormField>
                  <FormField label="Display name (optional)" htmlFor="modal-invite-name">
                    {({ id }) => (
                      <Input
                        id={id}
                        type="text"
                        value={inviteDisplayName}
                        onChange={(e) => {
                          setInviteDisplayName(e.target.value)
                          setModalReviewOpen(false)
                        }}
                        placeholder="Full name"
                      />
                    )}
                  </FormField>
                </div>
              )}

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <FormField label="Role" htmlFor="modal-staff-role" required>
                  {({ id }) => (
                    <Select
                      id={id}
                      value={modalRole}
                      onChange={(e) => {
                        setModalRole(e.target.value as AdminStaffRole | '')
                        setSelectedJurCode('')
                        setModalReviewOpen(false)
                        setModalError(null)
                      }}
                      required
                    >
                      <option value="">Select role</option>
                      <option value="officer">Officer</option>
                      <option value="admin">Department Admin</option>
                    </Select>
                  )}
                </FormField>

                <FormField label="Department" htmlFor="modal-department" required>
                  {({ id }) => (
                    <Select
                      id={id}
                      value={selectedDeptCode}
                      onChange={(e) => {
                        setSelectedDeptCode(e.target.value)
                        setSelectedJurCode('')
                        setModalReviewOpen(false)
                        setModalError(null)
                      }}
                      required
                    >
                      <option value="">Select department</option>
                      {departments.map((d) => (
                        <option key={d.id} value={d.source_department_id}>
                          {d.department_name}
                        </option>
                      ))}
                    </Select>
                  )}
                </FormField>
              </div>

              <FormField
                label={
                  modalRole === 'officer'
                    ? 'Jurisdiction'
                    : 'Jurisdiction (optional for department-wide)'
                }
                htmlFor="modal-jurisdiction"
                required={modalRole === 'officer'}
              >
                {({ id }) => (
                  <Select
                    id={id}
                    value={selectedJurCode}
                    disabled={!selectedModalDept}
                    onChange={(e) => {
                      setSelectedJurCode(e.target.value)
                      setModalReviewOpen(false)
                      setModalError(null)
                    }}
                    required={modalRole === 'officer'}
                  >
                    <option value="">
                      {!selectedModalDept
                        ? 'Select department first'
                        : modalRole === 'officer'
                          ? 'Select mapped jurisdiction'
                          : 'Department-wide'}
                    </option>
                    {modalAllowedJurisdictions.map((j) => (
                      <option key={j.id} value={j.jurisdiction_code}>
                        {j.name} ({j.jurisdiction_level})
                      </option>
                    ))}
                  </Select>
                )}
              </FormField>

              <FormField label="Expiration (optional, IST)" htmlFor="modal-expiry">
                {({ id }) => (
                  <Input
                    id={id}
                    type="datetime-local"
                    value={modalExpiresAtIst}
                    onChange={(e) => {
                      setModalExpiresAtIst(e.target.value)
                      setModalReviewOpen(false)
                      setModalError(null)
                    }}
                  />
                )}
              </FormField>

              <FormField label="Audit reason (optional)" htmlFor="modal-reason">
                {({ id }) => (
                  <Input
                    id={id}
                    type="text"
                    value={modalReason}
                    onChange={(e) => {
                      setModalReason(e.target.value)
                      setModalReviewOpen(false)
                      setModalError(null)
                    }}
                    placeholder="Reason recorded in audit log"
                  />
                )}
              </FormField>

              {modalError && <InlineNotice tone="danger" description={modalError} />}

              <div className="flex justify-end gap-2 pt-1">
                <Button variant="secondary" size="sm" onClick={handleCloseModal}>
                  Cancel
                </Button>
                <Button
                  type="submit"
                  variant="primary"
                  size="sm"
                  disabled={Boolean(modalValidationIssue)}
                >
                  Review assignment
                </Button>
              </div>
            </form>
          </div>
        )}
      </ModalDialog>
    </WorkspaceShell>
  )
}
