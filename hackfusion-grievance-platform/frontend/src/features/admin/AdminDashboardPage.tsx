import React, { useCallback, useEffect, useState } from 'react'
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
  const [authState, setAuthState] = useState<'checking' | 'authorized' | 'unauthenticated' | 'forbidden'>(
    'checking',
  )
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
        const opts = await fetchAdminOptions()
        if (!active) return
        setDepartments(opts.departments)
        setJurisdictions(opts.jurisdictions)
      } catch (err) {
        if (!active) return
        if (err instanceof LokSunoApiError && err.status === 401) {
          setAuthState('unauthenticated')
        } else {
          setAuthState('forbidden')
        }
      }
    }
    void init()
    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    if (authState !== 'authorized') return
    let active = true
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

    Promise.all([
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
      .then(([sumRes, listRes]) => {
        if (!active) return
        setSummary(sumRes)
        setUsers(listRes.items)
        setTotalUsersCount(listRes.total)
        setPageError(null)
      })
      .catch((err) => {
        if (!active) return
        setPageError(err instanceof Error ? err.message : 'Failed to load user directory.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
    }
  }, [authState, activeTab, departmentId, jurisdictionId, search, offset])

  const handleSignOut = async () => {
    await signOutCitizenSession()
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
      <div className="min-h-screen bg-slate-50 flex items-center justify-center p-6">
        <p className="text-sm text-slate-600">Verifying administrator session...</p>
      </div>
    )
  }

  if (authState === 'unauthenticated') {
    return (
      <div className="min-h-screen bg-slate-50 flex items-center justify-center p-6">
        <div className="max-w-md w-full bg-white border border-slate-200 rounded-xl p-6 text-center space-y-4">
          <h1 className="text-lg font-semibold text-slate-900">Administrator Sign-In Required</h1>
          <p className="text-sm text-slate-600">
            Please sign in on the dedicated admin login page to access user and officer management.
          </p>
          <a
            href="/admin/login"
            className="inline-flex items-center justify-center rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-800"
          >
            Go to Admin Login
          </a>
        </div>
      </div>
    )
  }

  if (authState === 'forbidden') {
    return (
      <div className="min-h-screen bg-slate-50 flex items-center justify-center p-6">
        <div className="max-w-md w-full bg-white border border-red-200 rounded-xl p-6 text-center space-y-4">
          <h1 className="text-lg font-semibold text-red-800">Access Denied</h1>
          <p className="text-sm text-slate-600">
            Only active platform administrators can view the user directory or appoint officers.
          </p>
          <div className="flex justify-center gap-3">
            <a
              href="/"
              className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Citizen Portal
            </a>
            <button
              type="button"
              onClick={handleSignOut}
              className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-800"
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
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="bg-white border-b border-slate-200">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-4 flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="h-9 w-9 rounded-lg bg-slate-900 text-white flex items-center justify-center font-bold text-sm">
              LS
            </div>
            <div>
              <h1 className="text-lg font-bold tracking-tight text-slate-900">ADMIN PANEL</h1>
              <p className="text-xs text-slate-500">User &amp; Officer Management</p>
            </div>
          </div>

          <div className="flex items-center gap-4">
            {adminEmail && <span className="text-xs text-slate-600">{adminEmail}</span>}
            <button
              type="button"
              onClick={handleSignOut}
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
            >
              Sign Out
            </button>
          </div>
        </div>
      </header>

      <main className="max-w-6xl mx-auto px-4 sm:px-6 py-6 space-y-6">
        {/* Summary Cards */}
        <section className="grid grid-cols-1 sm:grid-cols-3 gap-4" aria-label="User summary">
          <div className="bg-white border border-slate-200 rounded-xl p-4">
            <p className="text-xs font-medium text-slate-500">Total Users</p>
            <p className="mt-1 text-2xl font-bold text-slate-900">{summary.total_users}</p>
          </div>
          <div className="bg-white border border-slate-200 rounded-xl p-4">
            <p className="text-xs font-medium text-slate-500">Officers</p>
            <p className="mt-1 text-2xl font-bold text-slate-900">{summary.total_officers}</p>
          </div>
          <div className="bg-white border border-slate-200 rounded-xl p-4">
            <p className="text-xs font-medium text-slate-500">Active Officers</p>
            <p className="mt-1 text-2xl font-bold text-emerald-700">{summary.active_officers}</p>
          </div>
        </section>

        {bannerMessage && (
          <div
            role="status"
            className="flex items-center justify-between rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800"
          >
            <span>{bannerMessage}</span>
            <button
              type="button"
              onClick={() => setBannerMessage(null)}
              className="text-xs font-medium text-emerald-700 hover:underline"
            >
              Dismiss
            </button>
          </div>
        )}

        {pageError && (
          <div
            role="alert"
            className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700"
          >
            {pageError}
          </div>
        )}

        {/* Search, Filter Tabs, Dropdowns & + Add Officer */}
        <section className="bg-white border border-slate-200 rounded-xl p-4 space-y-4">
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
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none focus:ring-1 focus:ring-slate-900"
              />
            </div>

            <button
              type="button"
              onClick={openAddOfficerModal}
              className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-800"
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
                  className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                    activeTab === tab.id
                      ? 'bg-slate-900 text-white'
                      : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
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
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-700"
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
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-700"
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
          <div className="overflow-x-auto border border-slate-200 rounded-lg">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50">
                <tr>
                  <th className="px-4 py-2.5 text-left text-xs font-semibold text-slate-600">Name</th>
                  <th className="px-4 py-2.5 text-left text-xs font-semibold text-slate-600">Email</th>
                  <th className="px-4 py-2.5 text-left text-xs font-semibold text-slate-600">Type</th>
                  <th className="px-4 py-2.5 text-left text-xs font-semibold text-slate-600">
                    Department
                  </th>
                  <th className="px-4 py-2.5 text-left text-xs font-semibold text-slate-600">Area</th>
                  <th className="px-4 py-2.5 text-left text-xs font-semibold text-slate-600">
                    Status
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {loading && users.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="px-4 py-6 text-center text-slate-500">
                      Loading users...
                    </td>
                  </tr>
                ) : users.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="px-4 py-6 text-center text-slate-500">
                      No matching users or officers found.
                    </td>
                  </tr>
                ) : (
                  users.map((u) => (
                    <tr key={u.user_id} className="hover:bg-slate-50">
                      <td className="px-4 py-2.5 font-medium text-slate-900">{u.display_name}</td>
                      <td className="px-4 py-2.5 text-slate-600">{u.email}</td>
                      <td className="px-4 py-2.5">
                        <span
                          className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${
                            u.user_type === 'Officer'
                              ? 'bg-sky-50 text-sky-800 border border-sky-200'
                              : 'bg-slate-100 text-slate-700'
                          }`}
                        >
                          {u.user_type}
                        </span>
                      </td>
                      <td className="px-4 py-2.5 text-slate-600">{u.department_name ?? '—'}</td>
                      <td className="px-4 py-2.5 text-slate-600">{u.jurisdiction_name ?? '—'}</td>
                      <td className="px-4 py-2.5">
                        <span
                          className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${
                            u.status === 'Active'
                              ? 'bg-emerald-50 text-emerald-700'
                              : u.status === 'Pending'
                                ? 'bg-amber-50 text-amber-800'
                                : 'bg-slate-100 text-slate-600'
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
          <div className="flex items-center justify-between text-xs text-slate-600">
            <span>
              Showing {totalUsersCount === 0 ? 0 : offset + 1}–
              {Math.min(offset + PAGE_SIZE, totalUsersCount)} of {totalUsersCount}
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
                className="rounded border border-slate-300 px-3 py-1 font-medium disabled:opacity-40"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={offset + PAGE_SIZE >= totalUsersCount}
                onClick={() => setOffset((o) => o + PAGE_SIZE)}
                className="rounded border border-slate-300 px-3 py-1 font-medium disabled:opacity-40"
              >
                Next
              </button>
            </div>
          </div>
        </section>
      </main>

      {/* Add Officer Modal */}
      {isModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="add-officer-title"
        >
          <div className="bg-white rounded-xl border border-slate-200 shadow-lg max-w-md w-full p-6 space-y-4">
            <div className="flex items-center justify-between">
              <h2 id="add-officer-title" className="text-base font-bold text-slate-900">
                Appoint Officer
              </h2>
              <button
                type="button"
                onClick={() => setIsModalOpen(false)}
                className="text-xs font-medium text-slate-500 hover:text-slate-900"
              >
                Close
              </button>
            </div>

            <div className="grid grid-cols-2 gap-2 rounded-lg bg-slate-100 p-1">
              <button
                type="button"
                onClick={() => {
                  setModalMode('existing')
                  setModalError(null)
                }}
                className={`rounded-md py-1.5 text-xs font-semibold ${
                  modalMode === 'existing' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-600'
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
                className={`rounded-md py-1.5 text-xs font-semibold ${
                  modalMode === 'invite' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-600'
                }`}
              >
                Invite by Email
              </button>
            </div>

            <form className="space-y-4" onSubmit={handleAppointSubmit}>
              {modalMode === 'existing' ? (
                <div>
                  <label htmlFor="select-existing-user" className="block text-xs font-medium text-slate-700">
                    Registered User
                  </label>
                  <select
                    id="select-existing-user"
                    value={selectedUserId}
                    onChange={(e) => setSelectedUserId(e.target.value)}
                    required
                    className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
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
                    <label htmlFor="invite-email" className="block text-xs font-medium text-slate-700">
                      Email Address
                    </label>
                    <input
                      id="invite-email"
                      type="email"
                      required
                      value={inviteEmail}
                      onChange={(e) => setInviteEmail(e.target.value)}
                      placeholder="officer@loksuno.gov.in"
                      className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900"
                    />
                  </div>
                  <div>
                    <label htmlFor="invite-name" className="block text-xs font-medium text-slate-700">
                      Display Name (optional)
                    </label>
                    <input
                      id="invite-name"
                      type="text"
                      value={inviteDisplayName}
                      onChange={(e) => setInviteDisplayName(e.target.value)}
                      placeholder="Officer Full Name"
                      className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900"
                    />
                  </div>
                </>
              )}

              <div>
                <label htmlFor="officer-department" className="block text-xs font-medium text-slate-700">
                  Department
                </label>
                <select
                  id="officer-department"
                  value={selectedDeptCode}
                  onChange={(e) => setSelectedDeptCode(e.target.value)}
                  required
                  className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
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
                <label htmlFor="officer-jurisdiction" className="block text-xs font-medium text-slate-700">
                  Jurisdiction (Required)
                </label>
                <select
                  id="officer-jurisdiction"
                  value={selectedJurCode}
                  onChange={(e) => setSelectedJurCode(e.target.value)}
                  required
                  className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
                >
                  <option value="">Select jurisdiction...</option>
                  {jurisdictions.map((j) => (
                    <option key={j.id} value={j.jurisdiction_code}>
                      {j.name}
                    </option>
                  ))}
                </select>
              </div>

              <div className="rounded-lg bg-slate-50 border border-slate-200 px-3 py-2 text-xs text-slate-600">
                Role: <span className="font-semibold text-slate-900">Officer</span> (department &amp;
                jurisdiction scoped)
              </div>

              {modalError && (
                <div
                  role="alert"
                  className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700"
                >
                  {modalError}
                </div>
              )}

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setIsModalOpen(false)}
                  className="rounded-lg border border-slate-300 px-4 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={modalSubmitting}
                  className="rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-60"
                >
                  {modalSubmitting ? 'Appointing...' : 'Confirm Appointment'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}
