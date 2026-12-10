import { useCallback, useEffect, useState } from 'react'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { getOfficerNavItems } from '../officer-portal/officerNav'
import {
  createOfficerAiThread,
  fetchOfficerAiCapabilities,
  fetchOfficerAiThreadDetail,
  fetchOfficerAiThreads,
  resumeOfficerAiRun,
  sendOfficerAiMessage,
} from './api'
import { DepartmentEmailIntakePanel } from './components/DepartmentEmailIntakePanel'
import { OfficerKnowledgeCitationsPanel } from './components/OfficerKnowledgeCitationsPanel'
import { RunActivityPanel } from './components/RunActivityPanel'
import { SupervisorWorkAndDelegationSection } from './components/SupervisorOverviewPanels'
import { ToolActivityList } from './components/ToolActivityList'
import type {
  DepartmentAiThreadDetailResponse,
  DepartmentAiThreadSummary,
  DepartmentCapabilityView,
  OfficerAiCapabilitiesResponse,
} from './types'

type AiWorkspaceTab = 'assistant' | 'email_inbox' | 'work_delegation' | 'knowledge'

const AI_WORKSPACE_TABS: Array<[AiWorkspaceTab, string]> = [
  ['assistant', 'Ask AI Assistant'],
  ['email_inbox', 'Email Inbox'],
  ['work_delegation', 'AI Work & Delegation'],
  ['knowledge', 'Knowledge Base'],
]

function formatHealthBadge(status: DepartmentCapabilityView['runtime_health']['status']) {
  if (status === 'healthy') {
    return { label: 'Verified Healthy', classes: 'border-emerald-300 bg-emerald-50 text-emerald-800' }
  }
  if (status === 'degraded') {
    return { label: 'Degraded', classes: 'border-rose-300 bg-rose-50 text-rose-800' }
  }
  if (status === 'unverified') {
    return { label: 'Unverified', classes: 'border-amber-300 bg-amber-50 text-amber-800' }
  }
  return { label: 'Unavailable', classes: 'border-slate-300 bg-slate-100 text-slate-700' }
}

export function OfficerAiCapabilitiesPage() {
  const [data, setData] = useState<OfficerAiCapabilitiesResponse | null>(null)
  const [selectedDeptId, setSelectedDeptId] = useState<string>('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [threads, setThreads] = useState<DepartmentAiThreadSummary[]>([])
  const [selectedThreadId, setSelectedThreadId] = useState<string>('')
  const [threadDetail, setThreadDetail] = useState<DepartmentAiThreadDetailResponse | null>(null)
  const [threadsLoading, setThreadsLoading] = useState(false)
  const [refreshingDetail, setRefreshingDetail] = useState(false)
  const [sendingMessage, setSendingMessage] = useState(false)
  const [resumingRunId, setResumingRunId] = useState<string | null>(null)
  const [chatError, setChatError] = useState<string | null>(null)

  const [newThreadTitle, setNewThreadTitle] = useState('')
  const [grievanceRefInput, setGrievanceRefInput] = useState(() => {
    if (typeof window === 'undefined') return ''
    return new URLSearchParams(window.location.search).get('trackingRef')?.trim() ?? ''
  })
  const [activeTab, setActiveTab] = useState<AiWorkspaceTab>(() => {
    if (typeof window === 'undefined') return 'assistant'
    const tab = new URLSearchParams(window.location.search).get('tab')
    if (tab === 'email_inbox' || tab === 'work_delegation' || tab === 'knowledge') {
      return tab
    }
    return 'assistant'
  })
  const [composerText, setComposerText] = useState('')
  const [showNewSessionForm, setShowNewSessionForm] = useState(false)

  const loadThreadsForDepartment = useCallback(async (departmentId: string, preferredThreadId?: string) => {
    setThreadsLoading(true)
    setChatError(null)
    try {
      const list = await fetchOfficerAiThreads(departmentId)
      const safeList = Array.isArray(list) ? list : []
      setThreads(safeList)
      const nextId =
        (preferredThreadId && safeList.some((t) => t.id === preferredThreadId)
          ? preferredThreadId
          : safeList[0]?.id) ?? ''
      setSelectedThreadId(nextId)
      if (nextId) {
        const detail = await fetchOfficerAiThreadDetail(nextId)
        setThreadDetail(detail)
      } else {
        setThreadDetail(null)
      }
    } catch {
      // Keep capabilities view functional if no threads exist yet or API is unavailable.
      setThreads([])
      setSelectedThreadId('')
      setThreadDetail(null)
    } finally {
      setThreadsLoading(false)
    }
  }, [])

  useEffect(() => {
    let active = true
    const loadInitial = async () => {
      try {
        const response = await fetchOfficerAiCapabilities()
        if (!active) return
        setData(response)
        if (response.staff_departments.length > 0) {
          const initialDept = response.staff_departments[0]
          setSelectedDeptId(initialDept.department_id)
          if (initialDept.published) {
            void loadThreadsForDepartment(initialDept.department_id)
          }
        }
      } catch (err) {
        if (!active) return
        setError(
          err instanceof Error
            ? err.message
            : 'Unable to load published department AI capabilities.',
        )
      } finally {
        if (active) setLoading(false)
      }
    }
    void loadInitial()
    return () => {
      active = false
    }
  }, [loadThreadsForDepartment])

  const handleDepartmentChange = async (departmentId: string) => {
    setSelectedDeptId(departmentId)
    setLoading(true)
    setError(null)
    setChatError(null)
    try {
      const response = await fetchOfficerAiCapabilities(departmentId || undefined)
      setData(response)
      const dept =
        response.staff_departments.find((d) => d.department_id === departmentId) ??
        response.staff_departments[0]
      if (dept?.published) {
        await loadThreadsForDepartment(dept.department_id)
      } else {
        setThreads([])
        setSelectedThreadId('')
        setThreadDetail(null)
      }
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : 'Unable to load published department AI capabilities.',
      )
    } finally {
      setLoading(false)
    }
  }

  const activeDepartmentView =
    data?.staff_departments.find((d) => d.department_id === selectedDeptId) ??
    data?.staff_departments[0] ??
    null

  const handleSelectThread = async (threadId: string) => {
    setSelectedThreadId(threadId)
    setChatError(null)
    if (!threadId) {
      setThreadDetail(null)
      return
    }
    setRefreshingDetail(true)
    try {
      const detail = await fetchOfficerAiThreadDetail(threadId)
      setThreadDetail(detail)
    } catch (err) {
      setChatError(err instanceof Error ? err.message : 'Unable to load thread details.')
    } finally {
      setRefreshingDetail(false)
    }
  }

  const handleRefreshDetail = useCallback(async () => {
    if (!selectedThreadId) return
    setRefreshingDetail(true)
    try {
      const detail = await fetchOfficerAiThreadDetail(selectedThreadId)
      setThreadDetail(detail)
    } catch (err) {
      setChatError(err instanceof Error ? err.message : 'Unable to refresh run state.')
    } finally {
      setRefreshingDetail(false)
    }
  }, [selectedThreadId])

  const hasInFlightRun = Boolean(
    threadDetail?.runs.some((r) => r.status === 'running' || r.status === 'queued'),
  )

  useEffect(() => {
    if (!hasInFlightRun || !selectedThreadId) return
    const timer = window.setInterval(() => {
      void handleRefreshDetail()
    }, 2000)
    return () => {
      window.clearInterval(timer)
    }
  }, [hasInFlightRun, selectedThreadId, handleRefreshDetail])

  const handleCreateThread = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!activeDepartmentView) return
    setChatError(null)
    setThreadsLoading(true)
    try {
      const created = await createOfficerAiThread({
        department_id: activeDepartmentView.department_id,
        title: newThreadTitle.trim() || `${activeDepartmentView.department_name} Inquiry`,
        grievance_ref_or_id: grievanceRefInput.trim() || null,
      })
      setNewThreadTitle('')
      setShowNewSessionForm(false)
      await loadThreadsForDepartment(activeDepartmentView.department_id, created.id)
    } catch (err) {
      setChatError(err instanceof Error ? err.message : 'Unable to create conversation thread.')
      setThreadsLoading(false)
    }
  }

  const handleSendMessage = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!activeDepartmentView || !composerText.trim() || sendingMessage) return
    setChatError(null)
    setSendingMessage(true)
    try {
      let targetThreadId = selectedThreadId
      if (!targetThreadId) {
        const created = await createOfficerAiThread({
          department_id: activeDepartmentView.department_id,
          title:
            grievanceRefInput.trim()
              ? `Case ${grievanceRefInput.trim()}`
              : `${activeDepartmentView.department_name} Session`,
          grievance_ref_or_id: grievanceRefInput.trim() || null,
        })
        targetThreadId = created.id
        setSelectedThreadId(created.id)
      }

      const idempotencyKey =
        typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
          ? crypto.randomUUID()
          : `turn-${Date.now()}`

      await sendOfficerAiMessage(targetThreadId, {
        content: composerText.trim(),
        grievance_ref_or_id: grievanceRefInput.trim() || null,
        idempotency_key: idempotencyKey,
      })
      setComposerText('')
      const refreshedList = await fetchOfficerAiThreads(activeDepartmentView.department_id)
      setThreads(Array.isArray(refreshedList) ? refreshedList : [])
      const updatedDetail = await fetchOfficerAiThreadDetail(targetThreadId)
      setThreadDetail(updatedDetail)
    } catch (err) {
      setChatError(
        err instanceof Error
          ? err.message
          : 'The department AI employee run failed to complete.',
      )
      if (selectedThreadId) {
        try {
          const updatedDetail = await fetchOfficerAiThreadDetail(selectedThreadId)
          setThreadDetail(updatedDetail)
        } catch {
          // Preserve visible error banner
        }
      }
    } finally {
      setSendingMessage(false)
    }
  }

  const handleResumeRun = async (runId: string) => {
    if (!activeDepartmentView || resumingRunId) return
    setChatError(null)
    setResumingRunId(runId)
    try {
      await resumeOfficerAiRun(runId)
      const refreshedList = await fetchOfficerAiThreads(activeDepartmentView.department_id)
      setThreads(Array.isArray(refreshedList) ? refreshedList : [])
      if (selectedThreadId) {
        const updatedDetail = await fetchOfficerAiThreadDetail(selectedThreadId)
        setThreadDetail(updatedDetail)
      }
    } catch (err) {
      setChatError(
        err instanceof Error ? err.message : 'Unable to resume the interrupted AI run.',
      )
      if (selectedThreadId) {
        try {
          const updatedDetail = await fetchOfficerAiThreadDetail(selectedThreadId)
          setThreadDetail(updatedDetail)
        } catch {
          // Preserve error alert
        }
      }
    } finally {
      setResumingRunId(null)
    }
  }

  const openGrievance = (ref: string) => {
    window.history.pushState({}, '', `/officer?trackingRef=${encodeURIComponent(ref)}`)
    window.dispatchEvent(new PopStateEvent('popstate'))
  }

  return (
    <WorkspaceShell
      workspaceLabel="OFFICER WORKSPACE"
      breadcrumb="LOKSUNO / OFFICER / DEPARTMENT AI & MAIL"
      title="Department AI & Mail Workspace"
      subtitle="Consult your department AI assistant, process inbound Gmail intake, manage AI delegations, and inspect SOP knowledge."
      navItems={getOfficerNavItems('/officer/ai-capabilities')}
    >
      <div className="space-y-4">
        {loading ? (
          <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 text-sm text-[var(--ls-muted)]">
            Loading published AI employee capabilities…
          </div>
        ) : null}

        {error ? (
          <div
            role="alert"
            className="rounded-lg border border-rose-300 bg-rose-50 p-4 text-xs text-rose-900"
          >
            {error}
          </div>
        ) : null}

        {!loading && !error && data && data.staff_departments.length > 1 ? (
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-3 text-xs">
            <label htmlFor="officer-dept-select" className="font-semibold text-[var(--ls-ink)]">
              Authorized Department:
            </label>
            <select
              id="officer-dept-select"
              value={activeDepartmentView?.department_id ?? ''}
              onChange={(e) => {
                void handleDepartmentChange(e.target.value)
              }}
              className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
            >
              {data.staff_departments.map((d) => (
                <option key={d.department_id} value={d.department_id}>
                  {d.department_name} ({d.source_department_id})
                </option>
              ))}
            </select>
          </div>
        ) : null}

        {!loading && !error && activeDepartmentView ? (
          !activeDepartmentView.published ? (
            <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-base font-bold text-[var(--ls-ink)]">
                  {activeDepartmentView.department_name}
                </h2>
                <span className="rounded border border-slate-300 bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
                  Not Published
                </span>
              </div>
              <p className="mt-2 text-xs text-[var(--ls-muted)]">
                {activeDepartmentView.runtime_health.detail}
              </p>
            </div>
          ) : (
            <div className="space-y-4">
              {/* Identity + Revision Header */}
              <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="text-base font-bold text-[var(--ls-ink)]">
                        {activeDepartmentView.employee_name}
                      </h2>
                      <span className="rounded border border-emerald-300 bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-800">
                        Published Revision v{activeDepartmentView.published_revision_number}
                      </span>
                      <span className="rounded border border-[var(--ls-border)] bg-slate-50 px-2 py-0.5 font-mono text-[11px] text-[var(--ls-muted)]">
                        {activeDepartmentView.source_department_id}
                      </span>
                    </div>
                    <p className="mt-1.5 text-xs text-[var(--ls-ink)]">
                      {activeDepartmentView.purpose}
                    </p>
                    <p className="mt-1 text-[11px] text-[var(--ls-muted)]">
                      Model: {activeDepartmentView.model_provider} / {activeDepartmentView.model_name}
                      {activeDepartmentView.published_at
                        ? ` · Published ${new Date(activeDepartmentView.published_at).toLocaleString()}`
                        : ''}
                    </p>
                  </div>

                  {(() => {
                    const badge = formatHealthBadge(activeDepartmentView.runtime_health.status)
                    return (
                      <div className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] p-2.5 text-xs">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-[var(--ls-ink)]">Runtime / Health:</span>
                          <span className={`rounded border px-1.5 py-0.5 text-[11px] font-medium ${badge.classes}`}>
                            {badge.label}
                          </span>
                        </div>
                        <p className="mt-1 max-w-xs text-[11px] text-[var(--ls-muted)]">
                          {activeDepartmentView.runtime_health.detail}
                        </p>
                      </div>
                    )
                  })()}
                </div>
              </section>

              {/* Workspace Tabs */}
              <div
                className="flex flex-wrap gap-2 border-b border-[var(--ls-border)] pb-3"
                role="tablist"
                aria-label="Department AI Workspace Sections"
              >
                {AI_WORKSPACE_TABS.map(([tabKey, tabLabel]) => (
                  <button
                    key={tabKey}
                    type="button"
                    role="tab"
                    aria-selected={activeTab === tabKey}
                    onClick={() => setActiveTab(tabKey)}
                    className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                      activeTab === tabKey
                        ? 'bg-[#14213d] text-white'
                        : 'border border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]'
                    }`}
                  >
                    {tabLabel}
                  </button>
                ))}
              </div>

              {activeTab === 'email_inbox' ? (
                <DepartmentEmailIntakePanel onOpenGrievance={openGrievance} />
              ) : null}

              {activeTab === 'work_delegation' ? (
                <SupervisorWorkAndDelegationSection onOpenGrievance={openGrievance} />
              ) : null}

              {activeTab === 'knowledge' ? (
                <OfficerKnowledgeCitationsPanel departmentId={activeDepartmentView.department_id} />
              ) : null}

              {/* Conversation + Live Run Activity Workspace */}
              {activeTab === 'assistant' ? (
              <>
              <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
                <section
                  className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 lg:col-span-7"
                  aria-label="Officer AI Employee Conversation"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-border)] pb-3">
                    <div>
                      <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                        Consult {activeDepartmentView.employee_name}
                      </h3>
                      <p className="text-xs text-[var(--ls-muted)]">
                        Ask about assigned grievances, SLA deadlines, or permitted SOP guidance.
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      {threads.length > 0 ? (
                        <select
                          aria-label="Conversation Thread"
                          value={selectedThreadId}
                          onChange={(e) => {
                            void handleSelectThread(e.target.value)
                          }}
                          className="max-w-[220px] rounded border border-[var(--ls-border)] bg-white px-2.5 py-1 text-xs text-[var(--ls-ink)]"
                        >
                          {threads.map((t) => (
                            <option key={t.id} value={t.id}>
                              {t.title}
                              {t.grievance_ref ? ` (${t.grievance_ref})` : ''}
                            </option>
                          ))}
                        </select>
                      ) : null}
                      <button
                        type="button"
                        onClick={() => setShowNewSessionForm((prev) => !prev)}
                        className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1 text-xs font-medium text-[#14213d] hover:bg-[#f8fafc]"
                      >
                        {showNewSessionForm ? 'Cancel' : 'New Session'}
                      </button>
                    </div>
                  </div>

                  {showNewSessionForm ? (
                    <form
                      onSubmit={(e) => {
                        void handleCreateThread(e)
                      }}
                      className="mt-3 grid grid-cols-1 gap-2 rounded border border-[var(--ls-border)] bg-white p-3 text-xs sm:grid-cols-3"
                    >
                      <input
                        type="text"
                        placeholder="Session title"
                        value={newThreadTitle}
                        onChange={(e) => setNewThreadTitle(e.target.value)}
                        className="rounded border border-[var(--ls-border)] px-2.5 py-1.5 text-xs"
                      />
                      <input
                        type="text"
                        placeholder="Grievance ref (optional)"
                        value={grievanceRefInput}
                        onChange={(e) => setGrievanceRefInput(e.target.value)}
                        className="rounded border border-[var(--ls-border)] px-2.5 py-1.5 text-xs"
                      />
                      <button
                        type="submit"
                        disabled={threadsLoading}
                        className="rounded bg-[#14213d] px-3 py-1.5 font-medium text-white hover:opacity-95 disabled:opacity-50"
                      >
                        Create Session
                      </button>
                    </form>
                  ) : null}

                  {chatError ? (
                    <div
                      role="alert"
                      className="mt-3 rounded border border-rose-300 bg-rose-50 p-3 text-xs text-[#8b1e24]"
                    >
                      {chatError}
                    </div>
                  ) : null}

                  <div className="mt-3 max-h-[380px] space-y-3 overflow-y-auto pr-1">
                    {threadsLoading && !threadDetail ? (
                      <div className="rounded border border-[var(--ls-border)] bg-white p-4 text-xs text-[var(--ls-muted)]">
                        Loading saved conversation history…
                      </div>
                    ) : threadDetail && threadDetail.messages.length > 0 ? (
                      threadDetail.messages.map((msg) => (
                        <div
                          key={msg.id}
                          className={`rounded-md border p-3 text-xs ${
                            msg.role === 'officer'
                              ? 'border-[#14213d]/25 bg-white'
                              : 'border-[var(--ls-border)] bg-[#f8fafc]'
                          }`}
                        >
                          <div className="mb-1 flex items-center justify-between gap-2 text-[11px] text-[var(--ls-muted)]">
                            <span className="font-semibold text-[#14213d]">
                              {msg.role === 'officer'
                                ? 'Officer'
                                : activeDepartmentView.employee_name ?? 'AI Employee'}
                            </span>
                            <span>{new Date(msg.created_at).toLocaleTimeString()}</span>
                          </div>
                          <div className="whitespace-pre-wrap text-[var(--ls-ink)]">{msg.content}</div>
                          {msg.tool_calls_summary.length > 0 ? (
                            <div className="mt-2.5">
                              <ToolActivityList items={msg.tool_calls_summary} />
                            </div>
                          ) : null}
                        </div>
                      ))
                    ) : (
                      <div className="rounded border border-dashed border-[var(--ls-border)] bg-white p-4 text-xs text-[var(--ls-muted)]">
                        Ask a question below to inspect an authorized grievance or department SLA policy.
                      </div>
                    )}
                  </div>

                  <form
                    onSubmit={(e) => {
                      void handleSendMessage(e)
                    }}
                    className="mt-3 space-y-2 border-t border-[var(--ls-border)] pt-3"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <label htmlFor="officer-grievance-ref" className="text-[11px] font-medium text-[var(--ls-muted)]">
                        Grievance Ref (optional):
                      </label>
                      <input
                        id="officer-grievance-ref"
                        type="text"
                        placeholder="e.g. LS-2026-00012 or UUID"
                        value={grievanceRefInput}
                        onChange={(e) => setGrievanceRefInput(e.target.value)}
                        className="w-56 rounded border border-[var(--ls-border)] bg-white px-2.5 py-1 text-xs"
                      />
                    </div>
                    <textarea
                      aria-label="Ask department AI employee"
                      rows={3}
                      value={composerText}
                      onChange={(e) => setComposerText(e.target.value)}
                      placeholder="What is the current status of grievance LS-2026-00012?"
                      className="w-full rounded border border-[var(--ls-border)] bg-white p-2.5 text-xs text-[var(--ls-ink)]"
                    />
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[11px] text-[var(--ls-muted)]">
                        Active config pinned to v{activeDepartmentView.published_revision_number}.
                      </span>
                      <button
                        type="submit"
                        disabled={sendingMessage || !composerText.trim()}
                        className="rounded bg-[#14213d] px-3.5 py-1.5 text-xs font-medium text-white hover:opacity-95 disabled:opacity-50"
                      >
                        {sendingMessage ? 'Running AI Employee…' : 'Ask AI Employee'}
                      </button>
                    </div>
                  </form>
                </section>

                <div className="lg:col-span-5">
                  <RunActivityPanel
                    runs={threadDetail?.runs ?? []}
                    executionEvents={threadDetail?.execution_events ?? []}
                    refreshing={refreshingDetail}
                    resumingRunId={resumingRunId}
                    onRefresh={() => {
                      void handleRefreshDetail()
                    }}
                    onResumeRun={(runId) => {
                      void handleResumeRun(runId)
                    }}
                  />
                </div>
              </div>

              {/* Published Scope, Tool Grants & Connectors (compact reference) */}
              <details className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
                <summary className="cursor-pointer text-sm font-semibold text-[var(--ls-ink)]">
                  Published Scope, Tool Grants ({activeDepartmentView.tool_grants.length}) &amp; Connections ({activeDepartmentView.configured_connections.length})
                </summary>
                <div className="mt-4 space-y-4">
                  <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                    <section className="rounded-lg border border-[var(--ls-border)] bg-white p-4">
                      <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                        Department &amp; Jurisdiction Scope
                      </h3>
                      <p className="mt-1 text-xs text-[var(--ls-muted)]">
                        Department: <strong>{activeDepartmentView.department_name}</strong> (
                        {activeDepartmentView.scope_mode === 'department_all'
                          ? 'All department jurisdictions'
                          : 'Restricted jurisdictions'}
                        )
                      </p>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {activeDepartmentView.jurisdictions.map((j) => (
                          <span
                            key={j.id}
                            className="rounded border border-[var(--ls-border)] bg-white px-2 py-0.5 text-xs text-[var(--ls-ink)]"
                          >
                            {j.name} ({j.jurisdiction_code})
                          </span>
                        ))}
                      </div>

                      <h4 className="mt-4 text-xs font-medium text-[var(--ls-muted)]">
                        Enabled Capabilities
                      </h4>
                      <div className="mt-1.5 flex flex-wrap gap-1.5">
                        {activeDepartmentView.enabled_capabilities.length > 0 ? (
                          activeDepartmentView.enabled_capabilities.map((cap) => (
                            <span
                              key={cap}
                              className="rounded border border-slate-300 bg-slate-50 px-2 py-0.5 font-mono text-[11px] text-slate-800"
                            >
                              {cap}
                            </span>
                          ))
                        ) : (
                          <span className="text-xs text-[var(--ls-muted)]">None configured</span>
                        )}
                      </div>
                    </section>

                    <section className="rounded-lg border border-[var(--ls-border)] bg-white p-4">
                      <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                        Approval &amp; Escalation Guardrails
                      </h3>
                      {activeDepartmentView.approval_requirements ? (
                        <dl className="mt-2 space-y-1.5 text-xs">
                          <div className="flex justify-between gap-2">
                            <dt className="text-[var(--ls-muted)]">Approval Mode</dt>
                            <dd className="font-medium text-[var(--ls-ink)]">
                              {activeDepartmentView.approval_requirements.approval_mode}
                            </dd>
                          </div>
                          <div className="flex justify-between gap-2">
                            <dt className="text-[var(--ls-muted)]">Escalation Role</dt>
                            <dd className="font-medium text-[var(--ls-ink)]">
                              {activeDepartmentView.approval_requirements.escalation_role}
                            </dd>
                          </div>
                          <div className="flex justify-between gap-2">
                            <dt className="text-[var(--ls-muted)]">SLA Escalation Threshold</dt>
                            <dd className="font-medium tabular-nums text-[var(--ls-ink)]">
                              {activeDepartmentView.approval_requirements.sla_breach_escalate_minutes} min
                            </dd>
                          </div>
                          <div className="pt-1 text-[11px] text-[var(--ls-muted)]">
                            Human review required for:{' '}
                            {activeDepartmentView.approval_requirements.require_human_approval_for.join(
                              ', ',
                            ) || 'Platform defaults'}
                          </div>
                        </dl>
                      ) : null}
                    </section>
                  </div>

                  {/* Tool Grants */}
                  <section className="rounded-lg border border-[var(--ls-border)] bg-white p-4">
                    <h3 className="text-sm font-semibold text-[var(--ls-ink)] tabular-nums">
                      Available Tool Grants ({activeDepartmentView.tool_grants.length})
                    </h3>
                    {activeDepartmentView.tool_grants.length > 0 ? (
                      <div className="mt-2.5 grid grid-cols-1 gap-2 sm:grid-cols-2">
                        {activeDepartmentView.tool_grants.map((g) => (
                          <div
                            key={g.tool_name}
                            className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] p-2.5 text-xs"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-semibold text-[var(--ls-ink)]">{g.display_name}</span>
                              <span
                                className={`rounded border px-1.5 py-0.5 text-[11px] font-medium ${
                                  g.requires_human_approval
                                    ? 'border-amber-300 bg-amber-50 text-amber-800'
                                    : 'border-emerald-300 bg-emerald-50 text-emerald-800'
                                }`}
                              >
                                {g.requires_human_approval ? 'Requires Approval' : 'Direct Read / Propose'}
                              </span>
                            </div>
                            <div className="mt-0.5 font-mono text-[11px] text-[var(--ls-muted)]">
                              {g.tool_name}
                              {g.scope_patterns.length > 0
                                ? ` · scopes: ${g.scope_patterns.join(', ')}`
                                : ''}
                            </div>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <p className="mt-2 text-xs text-[var(--ls-muted)]">
                        No active tool grants published for this department.
                      </p>
                    )}
                  </section>

                  {/* Configured Connections */}
                  <section className="rounded-lg border border-[var(--ls-border)] bg-white p-4">
                    <h3 className="text-sm font-semibold text-[var(--ls-ink)] tabular-nums">
                      Configured Connections ({activeDepartmentView.configured_connections.length})
                    </h3>
                    {activeDepartmentView.configured_connections.length > 0 ? (
                      <div className="mt-2.5 space-y-2">
                        {activeDepartmentView.configured_connections.map((conn) => (
                          <div
                            key={conn.connector_key}
                            className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] p-2.5 text-xs"
                          >
                            <div>
                              <div className="font-semibold text-[var(--ls-ink)]">
                                {conn.display_name}{' '}
                                <span className="font-mono text-[11px] text-[var(--ls-muted)]">
                                  ({conn.connector_type})
                                </span>
                              </div>
                              {conn.scopes.length > 0 ? (
                                <div className="text-[11px] text-[var(--ls-muted)]">
                                  Scopes: {conn.scopes.join(', ')}
                                </div>
                              ) : null}
                              <div className="text-[11px] text-[var(--ls-muted)]">
                                {conn.last_health_detail || 'Not verified by a backend health check.'}
                              </div>
                            </div>
                            <span
                              className={`rounded border px-2 py-0.5 text-[11px] font-medium ${
                                conn.verification_status === 'verified'
                                  ? 'border-emerald-300 bg-emerald-50 text-emerald-800'
                                  : 'border-amber-300 bg-amber-50 text-amber-800'
                              }`}
                            >
                              {conn.verification_status === 'verified'
                                ? 'Verified'
                                : 'Configured (Unverified)'}
                            </span>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <p className="mt-2 text-xs text-[var(--ls-muted)]">
                        No external connectors configured in the published revision.
                      </p>
                    )}
                  </section>
                </div>
              </details>
              </>
              ) : null}
            </div>
          )
        ) : null}
      </div>
    </WorkspaceShell>
  )
}
