import React, { useCallback, useEffect, useState } from 'react'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import {
  appointExistingOfficer,
  fetchAdminOptions,
  fetchAdminSummary,
  fetchAdminUsers,
  inviteAndAppointOfficer,
  verifyAdminMe,
} from '../../services/adminApi'
import { signOutCitizenSession } from '../../services/authService'
import { LokSunoApiError } from '../../services/loksunoApi'
import type {
  AdminDepartmentOption,
  AdminJurisdictionOption,
  AdminSummary,
  AdminUserListItem,
} from '../../types/admin'

type FilterTab = 'all' | 'citizen' | 'officer' | 'active_officer' | 'inactive_officer'

const PAGE_SIZE = 20

export const AdminDashboardPage: React.FC = () => {
  const [authState, setAuthState] = useState<
    'checking' | 'authorized' | 'unauthenticated' | 'forbidden' | 'authError'
  >('checking')
  const [authErrorMsg, setAuthErrorMsg] = useState<string | null>(null)
  const [authRetryNonce, setAuthRetryNonce] = useState(0)
  const [adminEmail, setAdminEmail] = useState<string | null>(null)

  const [summary, setSummary] = useState<AdminSummary>({
    total_users: 0,
    total_officers: 0,
    active_officers: 0,
  })
  const [users, setUsers] = useState<AdminUserListItem[]>([])
  const [totalUsersCount, setTotalUsersCount] = useState(0)
  const [departments, setDepartments] = useState<AdminDepartmentOption[]>([])
  const [jurisdictions, setJurisdictions] = useState<AdminJurisdictionOption[]>([])

  const [activeTab, setActiveTab] = useState<FilterTab>('all')
  const [departmentId, setDepartmentId] = useState('')
  const [jurisdictionId, setJurisdictionId] = useState('')
  const [search, setSearch] = useState('')
  const [offset, setOffset] = useState(0)

  const [loading, setLoading] = useState(false)
  const [pageError, setPageError] = useState<string | null>(null)
  const [optionsError, setOptionsError] = useState<string | null>(null)
  const [bannerMessage, setBannerMessage] = useState<string | null>(null)

  // Add Officer Modal state
  const [isModalOpen, setIsModalOpen] = useState(false)
  const [modalMode, setModalMode] = useState<'existing' | 'invite'>('existing')
  const [selectedUserId, setSelectedUserId] = useState('')
  const [inviteEmail, setInviteEmail] = useState('')
  const [inviteDisplayName, setInviteDisplayName] = useState('')
  const [selectedDeptCode, setSelectedDeptCode] = useState('')
  const [selectedJurCode, setSelectedJurCode] = useState('')
  const [modalSubmitting, setModalSubmitting] = useState(false)
  const [modalError, setModalError] = useState<string | null>(null)

  const loadDirectory = useCallback(async () => {
    setLoading(true)
    setPageError(null)
    try {
      const userType =
        activeTab === 'citizen'
          ? 'citizen'
          : activeTab === 'officer' ||
              activeTab === 'active_officer' ||
              activeTab === 'inactive_officer'
            ? 'officer'
            : 'all'
      const officerStatus =
        activeTab === 'active_officer'
          ? 'active'
          : activeTab === 'inactive_officer'
            ? 'inactive'
            : 'all'

      const [sumRes, listRes] = await Promise.all([
        fetchAdminSummary(),
        fetchAdminUsers({
          user_type: userType,
          officer_status: officerStatus,
          department_id: departmentId || undefined,
          jurisdiction_id: jurisdictionId || undefined,
          search: search || undefined,
          limit: PAGE_SIZE,
          offset,
        }),
      ])
      setSummary(sumRes)
      setUsers(listRes.items)
      setTotalUsersCount(listRes.total)
    } catch (err) {
      setPageError(err instanceof Error ? err.message : 'Failed to load user directory.')
    } finally {
      setLoading(false)
    }
  }, [activeTab, departmentId, jurisdictionId, search, offset])

  useEffect(() => {
    let active = true
    async function init() {
      try {
        const me = await verifyAdminMe()
        if (!active) return
        setAdminEmail(me.email)
        setAuthState('authorized')
        setOptionsError(null)
        try {
          const opts = await fetchAdminOptions()
          if (!active) return
          setDepartments(opts.departments)
          setJurisdictions(opts.jurisdictions)
        } catch (optErr) {
          if (!active) return
          setOptionsError(
            optErr instanceof Error
              ? optErr.message
              : 'Administrator options could not be loaded.',
          )
        }
      } catch (err) {
        if (!active) return
        if (err instanceof LokSunoApiError && err.status === 401) {
          setAuthState('unauthenticated')
        } else if (err instanceof LokSunoApiError && err.status === 403) {
          setAuthState('forbidden')
        } else {
          setAuthErrorMsg(
            err instanceof Error
              ? err.message
              : 'Unable to verify administrator session right now.',
          )
          setAuthState('authError')
        }
      }
    }
    void init()
    return () => {
      active = false
    }
  }, [authRetryNonce])

  useEffect(() => {
    if (authState !== 'authorized') return
    const timer = window.setTimeout(() => {
      void loadDirectory()
    }, 0)
    return () => {
      window.clearTimeout(timer)
    }
  }, [authState, loadDirectory])

  const handleSignOut = async () => {
    const res = await signOutCitizenSession()
    if (!res.ok) {
      setPageError(res.error?.message || 'Sign-out failed. Please retry before leaving.')
      return
    }
    if (typeof window !== 'undefined') {
      window.location.assign('/admin/login')
    }
  }

  const openAddOfficerModal = () => {
    setModalMode('existing')
    setSelectedUserId('')
    setInviteEmail('')
    setInviteDisplayName('')
    setSelectedDeptCode(departments[0]?.source_department_id ?? '')
    setSelectedJurCode(jurisdictions[0]?.jurisdiction_code ?? '')
    setModalError(null)
    setIsModalOpen(true)
  }

  const handleAppointSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setModalError(null)

    if (!selectedDeptCode || !selectedJurCode) {
      setModalError('Both department and jurisdiction are required for officer appointments.')
      return
    }

    setModalSubmitting(true)
    try {
      if (modalMode === 'existing') {
        if (!selectedUserId) {
          setModalError('Please select a registered user.')
          return
        }
        const res = await appointExistingOfficer({
          user_id: selectedUserId,
          source_department_id: selectedDeptCode,
          jurisdiction_code: selectedJurCode,
        })
        setBannerMessage(res.message)
      } else {
        if (!inviteEmail.trim()) {
          setModalError('Please enter an email address to invite.')
          return
        }
        const res = await inviteAndAppointOfficer({
          email: inviteEmail.trim(),
          display_name: inviteDisplayName.trim() || undefined,
          source_department_id: selectedDeptCode,
          jurisdiction_code: selectedJurCode,
        })
        setBannerMessage(res.message)
      }
      setIsModalOpen(false)
      await loadDirectory()
    } catch (err) {
      setModalError(err instanceof Error ? err.message : 'Unable to complete officer appointment.')
    } finally {
      setModalSubmitting(false)
    }
  }

  if (authState === 'checking') {
    return (
      <div className="min-h-screen bg-[var(--ls-canvas)] flex items-center justify-center p-6">
        <p className="text-sm text-[var(--ls-muted)]">Verifying administrator session...</p>
      </div>
    )
  }

  if (authState === 'unauthenticated') {
    return (
      <div className="min-h-screen bg-[var(--ls-canvas)] flex items-center justify-center p-6">
        <div className="max-w-md w-full bg-[var(--ls-surface)] border border-[var(--ls-border-strong)]/45 rounded-lg p-6 text-center space-y-4">
          <h1 className="ls-serif text-xl font-bold text-[var(--ls-ink)]">Administrator Sign-In Required</h1>
          <p className="text-sm text-[var(--ls-muted)]">
            Please sign in on the dedicated admin login page to access user and officer management.
          </p>
          <a
            href="/admin/login"
            className="inline-flex items-center justify-center rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
          >
            Go to Admin Login
          </a>
        </div>
      </div>
    )
  }

  if (authState === 'authError') {
    return (
      <div className="min-h-screen bg-[var(--ls-canvas)] flex items-center justify-center p-6">
        <div className="max-w-md w-full bg-[var(--ls-surface)] border border-amber-300 rounded-lg p-6 text-center space-y-4">
          <h1 className="ls-serif text-xl font-bold text-[var(--ls-ink)]">
            Unable to Verify Administrator Session
          </h1>
          <p className="text-sm text-[var(--ls-muted)]">
            {authErrorMsg || 'A temporary server or network error interrupted verification.'}
          </p>
          <div className="flex justify-center gap-3">
            <button
              type="button"
              onClick={() => {
                setAuthState('checking')
                setAuthErrorMsg(null)
                setAuthRetryNonce((n) => n + 1)
              }}
              className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
            >
              Retry
            </button>
            <a
              href="/admin/login"
              className="rounded-md border border-[var(--ls-border)] bg-white px-4 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
            >
              Admin Login
            </a>
          </div>
        </div>
      </div>
    )
  }

  if (authState === 'forbidden') {
    return (
      <div className="min-h-screen bg-[var(--ls-canvas)] flex items-center justify-center p-6">
        <div className="max-w-md w-full bg-[var(--ls-surface)] border border-red-300 rounded-lg p-6 text-center space-y-4">
          <h1 className="ls-serif text-xl font-bold text-[var(--ls-brand-800)]">Access Denied</h1>
          <p className="text-sm text-[var(--ls-muted)]">
            Only active platform administrators can view the user directory or appoint officers.
          </p>
          <div className="flex justify-center gap-3">
            <a
              href="/"
              className="rounded-md border border-[var(--ls-border)] bg-white px-4 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
            >
              Citizen Portal
            </a>
            <button
              type="button"
              onClick={handleSignOut}
              className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
            >
              Sign Out
            </button>
          </div>
        </div>
      </div>
    )
  }

  const tabs: { id: FilterTab; label: string }[] = [
    { id: 'all', label: 'All Users' },
    { id: 'citizen', label: 'Citizens' },
    { id: 'officer', label: 'Officers' },
    { id: 'active_officer', label: 'Active Officers' },
    { id: 'inactive_officer', label: 'Inactive Officers' },
  ]

  return (
    <WorkspaceShell
      workspaceLabel="ADMIN WORKSPACE"
      breadcrumb="LOKSUNO / ADMINISTRATOR"
      title="User & Officer Management"
      subtitle="Manage citizens, officers and their access, departments and jurisdictions from one page."
      navItems={[
        {
          id: 'admin_users',
          label: 'User & Officer Management',
          href: '/admin',
          active: true,
        },
        {
          id: 'admin_ai_employees',
          label: 'AI Employees',
          href: '/admin/ai-employees',
          active: false,
        },
      ]}
      userLabel={adminEmail}
      showLanguageAndA11y={false}
      onSignOut={() => void handleSignOut()}
      signOutLabel="Sign Out"
      helpHref="/help"
    >
      <div className="space-y-6">
        {/* Summary Cards */}
        <section className="grid grid-cols-1 sm:grid-cols-3 gap-4" aria-label="User summary">
          <div className="bg-[var(--ls-surface)] border border-[var(--ls-border)] rounded-lg p-4">
            <p className="text-xs font-medium text-[var(--ls-muted)]">Total Users</p>
            <p className="mt-1 text-3xl font-bold tabular-nums text-[var(--ls-ink)]">{summary.total_users}</p>
          </div>
          <div className="bg-[var(--ls-surface)] border border-[var(--ls-border)] rounded-lg p-4">
            <p className="text-xs font-medium text-[var(--ls-muted)]">Officers</p>
            <p className="mt-1 text-3xl font-bold tabular-nums text-[var(--ls-ink)]">{summary.total_officers}</p>
          </div>
          <div className="bg-[var(--ls-surface)] border border-[var(--ls-border)] rounded-lg p-4">
            <p className="text-xs font-medium text-[var(--ls-muted)]">Active Officers</p>
            <p className="mt-1 text-3xl font-bold tabular-nums text-[var(--ls-brand-800)]">{summary.active_officers}</p>
          </div>
        </section>

        {bannerMessage && (
          <div
            role="status"
            className="flex items-center justify-between rounded-md border border-emerald-300 bg-[#E6F4EA] px-4 py-3 text-sm text-[#166534]"
          >
            <span>{bannerMessage}</span>
            <button
              type="button"
              onClick={() => setBannerMessage(null)}
              className="text-xs font-semibold text-[#166534] underline"
            >
              Dismiss
            </button>
          </div>
        )}

        {(pageError || optionsError) && (
          <div
            role="alert"
            className="rounded-md border border-red-300 bg-[#FDECEC] px-4 py-3 text-sm text-red-900"
          >
            {pageError || optionsError}
          </div>
        )}

        {/* Search, Filter Tabs, Dropdowns & + Add Officer */}
        <section className="bg-[var(--ls-surface)] border border-[var(--ls-border)] rounded-lg p-4 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex-1 min-w-[220px] max-w-md">
              <label htmlFor="admin-user-search" className="sr-only">
                Search users
              </label>
              <input
                id="admin-user-search"
                type="search"
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value)
                  setOffset(0)
                }}
                placeholder="Search users by name or email..."
                className="w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3.5 py-2 text-sm text-[var(--ls-ink)] placeholder:text-stone-400 focus:border-[var(--ls-brand-800)] focus:outline-none"
              />
            </div>

            <button
              type="button"
              onClick={openAddOfficerModal}
              className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
            >
              + Add Officer
            </button>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="User type filter">
              {tabs.map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={activeTab === tab.id}
                  onClick={() => {
                    setActiveTab(tab.id)
                    setOffset(0)
                  }}
                  className={`rounded-md border px-3 py-1.5 text-xs font-semibold transition-colors ${
                    activeTab === tab.id
                      ? 'border-[var(--ls-brand-800)] bg-[var(--ls-brand-800)] text-white'
                      : 'border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]'
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap gap-2">
              <select
                aria-label="Filter by department"
                value={departmentId}
                onChange={(e) => {
                  setDepartmentId(e.target.value)
                  setOffset(0)
                }}
                className="rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs text-[var(--ls-ink)]"
              >
                <option value="">All Departments</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.department_name}
                  </option>
                ))}
              </select>

              <select
                aria-label="Filter by jurisdiction"
                value={jurisdictionId}
                onChange={(e) => {
                  setJurisdictionId(e.target.value)
                  setOffset(0)
                }}
                className="rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs text-[var(--ls-ink)]"
              >
                <option value="">All Jurisdictions</option>
                {jurisdictions.map((j) => (
                  <option key={j.id} value={j.id}>
                    {j.name}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* Users & Officers Table */}
          <div className="overflow-x-auto border border-[var(--ls-border)] rounded-md">
            <table className="min-w-full divide-y divide-[var(--ls-border)] text-sm">
              <thead className="bg-[var(--ls-surface-paper)]">
                <tr>
                  <th className="px-4 py-2.5 text-left text-xs font-bold text-[var(--ls-ink)]">Name</th>
                  <th className="px-4 py-2.5 text-left text-xs font-bold text-[var(--ls-ink)]">Email</th>
                  <th className="px-4 py-2.5 text-left text-xs font-bold text-[var(--ls-ink)]">Type</th>
                  <th className="px-4 py-2.5 text-left text-xs font-bold text-[var(--ls-ink)]">
                    Department
                  </th>
                  <th className="px-4 py-2.5 text-left text-xs font-bold text-[var(--ls-ink)]">Area</th>
                  <th className="px-4 py-2.5 text-left text-xs font-bold text-[var(--ls-ink)]">
                    Status
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--ls-border)] bg-white">
                {loading && users.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="px-4 py-6 text-center text-[var(--ls-muted)]">
                      Loading users...
                    </td>
                  </tr>
                ) : users.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="px-4 py-6 text-center text-[var(--ls-muted)]">
                      No matching users or officers found.
                    </td>
                  </tr>
                ) : (
                  users.map((u) => (
                    <tr key={u.user_id} className="hover:bg-[var(--ls-surface-paper)]/45">
                      <td className="px-4 py-2.5 font-medium text-[var(--ls-ink)]">{u.display_name}</td>
                      <td className="px-4 py-2.5 text-[var(--ls-muted)]">{u.email}</td>
                      <td className="px-4 py-2.5">
                        <span
                          className={`inline-flex rounded px-2 py-0.5 text-xs font-semibold ${
                            u.user_type === 'Admin'
                              ? 'bg-[#EEF2FF] text-[#1E3A8A] border border-indigo-200'
                              : u.user_type === 'Officer'
                                ? 'bg-[#FDECEC] text-[var(--ls-brand-800)] border border-red-200'
                                : 'bg-[#EFECE6] text-[var(--ls-ink)] border border-[var(--ls-border)]'
                          }`}
                        >
                          {u.user_type}
                        </span>
                      </td>
                      <td className="px-4 py-2.5 text-[var(--ls-muted)]">{u.department_name ?? '—'}</td>
                      <td className="px-4 py-2.5 text-[var(--ls-muted)]">{u.jurisdiction_name ?? '—'}</td>
                      <td className="px-4 py-2.5">
                        <span
                          className={`inline-flex rounded px-2 py-0.5 text-xs font-semibold ${
                            u.status === 'Active'
                              ? 'bg-[#E6F4EA] text-[#166534] border border-emerald-200'
                              : u.status === 'Pending'
                                ? 'bg-[#FDF2D6] text-[#92400E] border border-amber-200'
                                : 'bg-[#FDECEC] text-[var(--ls-brand-800)] border border-red-200'
                          }`}
                        >
                          {u.status}
                        </span>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>

          {/* Pagination */}
          <div className="flex items-center justify-between text-xs text-[var(--ls-muted)]">
            <span>
              Showing {totalUsersCount === 0 ? 0 : offset + 1}–
              {Math.min(offset + PAGE_SIZE, totalUsersCount)} of {totalUsersCount}
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
                className="rounded border border-[var(--ls-border)] bg-white px-3 py-1 font-medium text-[var(--ls-ink)] disabled:opacity-40"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={offset + PAGE_SIZE >= totalUsersCount}
                onClick={() => setOffset((o) => o + PAGE_SIZE)}
                className="rounded border border-[var(--ls-border)] bg-white px-3 py-1 font-medium text-[var(--ls-ink)] disabled:opacity-40"
              >
                Next
              </button>
            </div>
          </div>
        </section>
      </div>

      {/* Add Officer Modal */}
      {isModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="add-officer-title"
        >
          <div className="bg-[var(--ls-surface)] rounded-lg border-2 border-[var(--ls-border-strong)] shadow-xl max-w-md w-full p-6 space-y-4">
            <div className="flex items-center justify-between border-b border-[var(--ls-border)] pb-3">
              <h2 id="add-officer-title" className="ls-serif text-lg font-bold text-[var(--ls-ink)]">
                Appoint Officer
              </h2>
              <button
                type="button"
                onClick={() => setIsModalOpen(false)}
                className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
              >
                Close
              </button>
            </div>

            <div className="grid grid-cols-2 gap-2 rounded-md bg-[var(--ls-surface-paper)] p-1 border border-[var(--ls-border)]">
              <button
                type="button"
                onClick={() => {
                  setModalMode('existing')
                  setModalError(null)
                }}
                className={`rounded py-1.5 text-xs font-semibold ${
                  modalMode === 'existing'
                    ? 'bg-[var(--ls-brand-800)] text-white shadow-xs'
                    : 'text-[var(--ls-ink)] hover:bg-white/60'
                }`}
              >
                Existing User
              </button>
              <button
                type="button"
                onClick={() => {
                  setModalMode('invite')
                  setModalError(null)
                }}
                className={`rounded py-1.5 text-xs font-semibold ${
                  modalMode === 'invite'
                    ? 'bg-[var(--ls-brand-800)] text-white shadow-xs'
                    : 'text-[var(--ls-ink)] hover:bg-white/60'
                }`}
              >
                Invite by Email
              </button>
            </div>

            <form className="space-y-4" onSubmit={handleAppointSubmit}>
              {modalMode === 'existing' ? (
                <div>
                  <label htmlFor="select-existing-user" className="block text-xs font-semibold text-[var(--ls-ink)]">
                    Registered User
                  </label>
                  <select
                    id="select-existing-user"
                    value={selectedUserId}
                    onChange={(e) => setSelectedUserId(e.target.value)}
                    required
                    className="mt-1 block w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)]"
                  >
                    <option value="">Select a user...</option>
                    {users.map((u) => (
                      <option key={u.user_id} value={u.user_id}>
                        {u.display_name} ({u.email})
                      </option>
                    ))}
                  </select>
                </div>
              ) : (
                <>
                  <div>
                    <label htmlFor="invite-email" className="block text-xs font-semibold text-[var(--ls-ink)]">
                      Email Address
                    </label>
                    <input
                      id="invite-email"
                      type="email"
                      required
                      value={inviteEmail}
                      onChange={(e) => setInviteEmail(e.target.value)}
                      placeholder="officer@loksuno.gov.in"
                      className="mt-1 block w-full rounded-md border border-[var(--ls-border)] px-3 py-2 text-sm text-[var(--ls-ink)]"
                    />
                  </div>
                  <div>
                    <label htmlFor="invite-name" className="block text-xs font-semibold text-[var(--ls-ink)]">
                      Display Name (optional)
                    </label>
                    <input
                      id="invite-name"
                      type="text"
                      value={inviteDisplayName}
                      onChange={(e) => setInviteDisplayName(e.target.value)}
                      placeholder="Officer Full Name"
                      className="mt-1 block w-full rounded-md border border-[var(--ls-border)] px-3 py-2 text-sm text-[var(--ls-ink)]"
                    />
                  </div>
                </>
              )}

              <div>
                <label htmlFor="officer-department" className="block text-xs font-semibold text-[var(--ls-ink)]">
                  Department
                </label>
                <select
                  id="officer-department"
                  value={selectedDeptCode}
                  onChange={(e) => setSelectedDeptCode(e.target.value)}
                  required
                  className="mt-1 block w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)]"
                >
                  <option value="">Select department...</option>
                  {departments.map((d) => (
                    <option key={d.id} value={d.source_department_id}>
                      {d.department_name}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label htmlFor="officer-jurisdiction" className="block text-xs font-semibold text-[var(--ls-ink)]">
                  Jurisdiction (Required)
                </label>
                <select
                  id="officer-jurisdiction"
                  value={selectedJurCode}
                  onChange={(e) => setSelectedJurCode(e.target.value)}
                  required
                  className="mt-1 block w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)]"
                >
                  <option value="">Select jurisdiction...</option>
                  {jurisdictions.map((j) => (
                    <option key={j.id} value={j.jurisdiction_code}>
                      {j.name}
                    </option>
                  ))}
                </select>
              </div>

              <div className="rounded-md bg-[var(--ls-surface-paper)] border border-[var(--ls-border)] px-3 py-2 text-xs text-[var(--ls-muted)]">
                Role: <span className="font-semibold text-[var(--ls-ink)]">Officer</span> (department &amp;
                jurisdiction scoped)
              </div>

              {modalError && (
                <div
                  role="alert"
                  className="rounded-md border border-red-300 bg-[#FDECEC] px-3 py-2 text-xs text-red-900"
                >
                  {modalError}
                </div>
              )}

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setIsModalOpen(false)}
                  className="rounded-md border border-[var(--ls-border)] bg-white px-4 py-2 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={modalSubmitting}
                  className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-xs font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-60"
                >
                  {modalSubmitting ? 'Appointing...' : 'Confirm Appointment'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </WorkspaceShell>
  )
}
