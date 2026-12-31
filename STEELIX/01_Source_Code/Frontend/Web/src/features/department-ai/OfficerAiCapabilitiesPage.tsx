import { useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, PanelLeft } from 'lucide-react'
import {
  Button,
  InlineNotice,
  StatusBadge,
  type BadgeTone,
} from '../../components/ui'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { mapOfficerAiTab } from '../../routes/routeRegistry'
import { getCurrentCitizenSession, signOutAndRedirectToLogin } from '../../services/authService'
import { StaffScopeContext } from '../../services/staffScopeContext'
import { navigateSpa } from '../ai-support/tourEngine'
import { getAgenticNavItems, getOfficerUserMenuItems } from '../officer-portal/officerNav'
import {
  createOfficerAiThread,
  fetchOfficerAiCapabilities,
  fetchOfficerAiThreadDetail,
  fetchOfficerAiThreads,
  fetchStaffAiOverview,
  fetchWorkItemsPaged,
  resumeOfficerAiRun,
  sendOfficerAiMessage,
} from './api'
import { AssistantMarkdown } from './components/AssistantMarkdown'
import { DepartmentEmailIntakePanel } from './components/DepartmentEmailIntakePanel'
import { DepartmentWorkItemsPanel } from './components/DepartmentWorkItemsPanel'
import { OfficerKnowledgeCitationsPanel } from './components/OfficerKnowledgeCitationsPanel'
import { RunActivityPanel } from './components/RunActivityPanel'
import { ToolActivityList } from './components/ToolActivityList'
import type {
  AiActionApprovalRecord,
  DepartmentAiThreadDetailResponse,
  DepartmentAiThreadSummary,
  DepartmentCapabilityView,
  DepartmentWorkExecutionRecord,
  OfficerAiCapabilitiesResponse,
} from './types'

type AiWorkspaceTab = 'assistant' | 'email_inbox' | 'work_delegation' | 'knowledge'
type InspectorTab = 'activity' | 'queue' | 'approvals' | 'scope'

const STARTER_PROMPTS = [
  'Summarize open cases and SLA risks in my department',
  'What are the hotspots and what can ML models predict?',
  'Which grievances have pending approvals or waits?',
  'Check preventive inspection candidates and demand status',
  'Check active policy & precedents for the linked case',
]

function formatHealthStatus(
  status: DepartmentCapabilityView['runtime_health']['status'],
  source?: string,
): { label: string; tone: BadgeTone } {
  if (status === 'healthy' && source === 'persisted_health_check') {
    return { label: 'Verified Healthy', tone: 'success' }
  }
  if (status === 'degraded') return { label: 'Degraded', tone: 'danger' }
  if (status === 'unverified') {
    return {
      label: 'Unverified',
      tone: 'warning',
    }
  }
  return { label: 'Unavailable', tone: 'neutral' }
}

export function OfficerAiCapabilitiesPage() {
  const staffScope = useContext(StaffScopeContext)
  const isAdmin = Boolean(staffScope?.isAdmin)
  const [userEmail, setUserEmail] = useState<string | null>(null)

  const [data, setData] = useState<OfficerAiCapabilitiesResponse | null>(null)
  const [selectedDeptId, setSelectedDeptId] = useState<string>('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [threads, setThreads] = useState<DepartmentAiThreadSummary[]>([])
  const [selectedThreadId, setSelectedThreadId] = useState<string>('')
  const [threadDetail, setThreadDetail] = useState<DepartmentAiThreadDetailResponse | null>(null)
  const [threadsLoading, setThreadsLoading] = useState(false)
  const [historyError, setHistoryError] = useState<string | null>(null)
  const [refreshingDetail, setRefreshingDetail] = useState(false)
  const [sendingMessage, setSendingMessage] = useState(false)
  const [resumingRunId, setResumingRunId] = useState<string | null>(null)
  const [chatError, setChatError] = useState<string | null>(null)

  const [historyOpen, setHistoryOpen] = useState(true)
  const [inspectorOpen, setInspectorOpen] = useState(true)
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>('scope')
  const [expandedToolsByMsg, setExpandedToolsByMsg] = useState<Record<string, boolean>>({})

  const [queueItems, setQueueItems] = useState<DepartmentWorkExecutionRecord[]>([])
  const [pendingApprovals, setPendingApprovals] = useState<AiActionApprovalRecord[]>([])
  const [signalsLoading, setSignalsLoading] = useState(false)

  const [grievanceRefInput, setGrievanceRefInput] = useState(() => {
    if (typeof window === 'undefined') return ''
    return new URLSearchParams(window.location.search).get('trackingRef')?.trim() ?? ''
  })
  const [activeTab, setActiveTab] = useState<AiWorkspaceTab>(() => {
    if (typeof window === 'undefined') return 'assistant'
    const params = new URLSearchParams(window.location.search)
    return mapOfficerAiTab(params.get('view') ?? params.get('tab'))
  })
  const [composerText, setComposerText] = useState('')
  const messagesEndRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    let active = true
    void Promise.resolve(getCurrentCitizenSession()).then((s) => {
      if (active) setUserEmail(s?.email ?? null)
    })
    return () => {
      active = false
    }
  }, [])

  const loadThreadsForDepartment = useCallback(
    async (departmentId: string, preferredThreadId?: string) => {
      setThreadsLoading(true)
      setHistoryError(null)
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
          if (detail.runs.length > 0) {
          setInspectorTab('activity')
        }
        setThreadDetail(detail)
        } else {
          setThreadDetail(null)
        }
      } catch (err) {
        setThreads([])
        setSelectedThreadId('')
        setThreadDetail(null)
        setHistoryError(
          err instanceof Error
            ? err.message
            : 'Could not load saved conversation history. You can start a new chat below.',
        )
      } finally {
        setThreadsLoading(false)
      }
    },
    [],
  )

  const loadDepartmentSignals = useCallback(async (refFilter?: string) => {
    setSignalsLoading(true)
    try {
      const [overviewRes, workRes] = await Promise.allSettled([
        fetchStaffAiOverview(refFilter || undefined),
        fetchWorkItemsPaged({ bucket: 'all', limit: 12 }),
      ])
      if (overviewRes.status === 'fulfilled') {
        const apps = overviewRes.value?.approvals ?? []
        setPendingApprovals(apps.filter((a) => a.status === 'PENDING'))
      }
      if (workRes.status === 'fulfilled') {
        setQueueItems(workRes.value?.items ?? [])
      }
    } finally {
      setSignalsLoading(false)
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
        void loadDepartmentSignals(grievanceRefInput.trim() || undefined)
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
  }, [loadThreadsForDepartment, loadDepartmentSignals]) // eslint-disable-line react-hooks/exhaustive-deps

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
      void loadDepartmentSignals(grievanceRefInput.trim() || undefined)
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
      if (detail.thread.grievance_ref) {
        setGrievanceRefInput(detail.thread.grievance_ref)
      }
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
      void loadDepartmentSignals(grievanceRefInput.trim() || undefined)
    } catch (err) {
      setChatError(err instanceof Error ? err.message : 'Unable to refresh run state.')
    } finally {
      setRefreshingDetail(false)
    }
  }, [selectedThreadId, grievanceRefInput, loadDepartmentSignals])

  const hasInFlightRun = Boolean(
    threadDetail?.runs.some((r) => r.status === 'running' || r.status === 'queued'),
  )

  useEffect(() => {
    if (!hasInFlightRun || !selectedThreadId) return
    const timer = window.setInterval(() => {
      void handleRefreshDetail()
    }, 2000)
    return () => window.clearInterval(timer)
  }, [hasInFlightRun, selectedThreadId, handleRefreshDetail])

  useEffect(() => {
    if (typeof messagesEndRef.current?.scrollIntoView === 'function') {
      messagesEndRef.current.scrollIntoView({ behavior: 'smooth' })
    }
  }, [threadDetail?.messages.length])

  const handleNewChat = () => {
    setSelectedThreadId('')
    setThreadDetail(null)
    setChatError(null)
    setActiveTab('assistant')
  }

  const sendPromptText = async (rawText: string) => {
    const text = rawText.trim()
    if (!activeDepartmentView || !text || sendingMessage) return
    setChatError(null)
    setSendingMessage(true)
    try {
      let targetThreadId = selectedThreadId
      if (!targetThreadId) {
        const created = await createOfficerAiThread({
          department_id: activeDepartmentView.department_id,
          title: grievanceRefInput.trim()
            ? `Case ${grievanceRefInput.trim()}`
            : text.slice(0, 60),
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
        content: text,
        grievance_ref_or_id: grievanceRefInput.trim() || null,
        idempotency_key: idempotencyKey,
      })
      setComposerText('')
      const refreshedList = await fetchOfficerAiThreads(activeDepartmentView.department_id)
      setThreads(Array.isArray(refreshedList) ? refreshedList : [])
      const updatedDetail = await fetchOfficerAiThreadDetail(targetThreadId)
      setThreadDetail(updatedDetail)
      if (updatedDetail.runs.length > 0) {
        setInspectorTab('activity')
        setInspectorOpen(true)
      }
      void loadDepartmentSignals(grievanceRefInput.trim() || undefined)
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
          // Keep existing error banner
        }
      }
    } finally {
      setSendingMessage(false)
    }
  }

  const handleSendMessage = async (e: React.FormEvent) => {
    e.preventDefault()
    await sendPromptText(composerText)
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
    } finally {
      setResumingRunId(null)
    }
  }

  const openGrievance = (ref: string) => {
    navigateSpa(`/officer/grievances/${encodeURIComponent(ref)}`)
  }

  const implementedToolGrants = useMemo(() => {
    return (activeDepartmentView?.tool_grants ?? []).filter(
      (g) => g.tool_name !== 'recommend_triage',
    )
  }, [activeDepartmentView])

  const healthBadge = activeDepartmentView
    ? formatHealthStatus(
        activeDepartmentView.runtime_health.status,
        activeDepartmentView.runtime_health.source,
      )
    : null

  const attentionCount = useMemo(
    () =>
      queueItems.filter((w) =>
        ['FAILED', 'BLOCKED', 'NEEDS_OFFICER_REVIEW', 'AWAITING_APPROVAL'].includes(
          String(w.work_item?.status || '').toUpperCase(),
        ),
      ).length,
    [queueItems],
  )

  return (
    <WorkspaceShell
      workspaceLabel="AGENTIC OPERATIONS"
      title="AI Employee"
      subtitle="Department-scoped review workspace for case analysis, approvals, policy checks, and outreach drafts."
      navItems={getAgenticNavItems('/officer/ai', { isAdmin })}
      userMenuItems={getOfficerUserMenuItems()}
      userLabel={userEmail}
      onSignOut={() => void signOutAndRedirectToLogin()}
    >
      {loading && (
        <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6 text-sm text-[var(--ls-muted)]">
          Loading department AI Employee workspace…
        </div>
      )}

      {error && (
        <div className="mb-4">
          <InlineNotice tone="danger" title="Unable to load AI Employee" description={error} />
        </div>
      )}

      {!loading && activeTab === 'email_inbox' && (
        <div className="space-y-4">
          <div className="flex items-center gap-2">
            <Button size="sm" variant="secondary" onClick={() => setActiveTab('assistant')}>
              ← Back to AI Employee
            </Button>
          </div>
          <DepartmentEmailIntakePanel
            departmentId={activeDepartmentView?.department_id}
            onOpenGrievance={openGrievance}
          />
        </div>
      )}

      {!loading && !error && activeTab === 'work_delegation' && activeDepartmentView && (
        <div className="space-y-4">
          <div className="flex items-center gap-2">
            <Button size="sm" variant="secondary" onClick={() => setActiveTab('assistant')}>
              ← Back to AI Employee
            </Button>
          </div>
          <DepartmentWorkItemsPanel onOpenGrievance={openGrievance} />
        </div>
      )}

      {!loading && !error && activeTab === 'knowledge' && activeDepartmentView && (
        <div className="space-y-4">
          <div className="flex items-center gap-2">
            <Button size="sm" variant="secondary" onClick={() => setActiveTab('assistant')}>
              ← Back to AI Employee
            </Button>
          </div>
          <OfficerKnowledgeCitationsPanel departmentId={activeDepartmentView.department_id} />
        </div>
      )}

      {!loading && !error && activeTab === 'assistant' && activeDepartmentView && (
        !activeDepartmentView.published ? (
          <div className="space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-lg font-semibold text-[var(--ls-ink)]">
                {activeDepartmentView.department_name}
              </h2>
              <StatusBadge label="AI Employee Not Published" tone="neutral" />
            </div>
            <p className="text-sm text-[var(--ls-muted)]">
              {activeDepartmentView.runtime_health.detail} Department Mail stays available independently from AI employee publishing.
            </p>
            <Button size="sm" variant="secondary" onClick={() => setActiveTab('email_inbox')}>
              Open Department Mail
            </Button>
          </div>
        ) : (
          <div
            data-testid="officer-ai-employee-shell"
            className="flex h-[calc(100vh-148px)] min-h-[580px] overflow-hidden rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)]"
          >
            {/* LEFT: Collapsible Saved Chats & View Switcher */}
            {historyOpen && (
              <aside
                aria-label="Conversation history"
                className="flex w-64 shrink-0 flex-col border-r border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]"
              >
                <div className="border-b border-[var(--ls-divider)] p-3">
                  <button
                    type="button"
                    onClick={handleNewChat}
                    className="flex h-9 w-full items-center justify-center gap-1.5 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 text-sm font-medium text-[var(--ls-ink)] transition hover:bg-[var(--ls-surface)]"
                  >
                    <span>+ New chat</span>
                  </button>
                </div>

                <div className="flex-1 overflow-y-auto p-2 space-y-1">
                  {threadsLoading && threads.length === 0 ? (
                    <p className="px-2 py-3 text-xs text-[var(--ls-muted)]">Loading chats…</p>
                  ) : threads.length === 0 ? (
                    <p className="px-2 py-3 text-xs text-[var(--ls-muted)]">
                      No saved chats yet. Start a conversation to inspect cases or policies.
                    </p>
                  ) : (
                    threads.map((t) => {
                      const active = t.id === selectedThreadId
                      return (
                        <button
                          key={t.id}
                          type="button"
                          onClick={() => void handleSelectThread(t.id)}
                          className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-xs transition ${
                            active
                              ? 'bg-[var(--ls-surface)] font-medium text-[var(--ls-ink)] shadow-[0_0_0_1px_var(--ls-divider)]'
                              : 'text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface)]/70'
                          }`}
                        >
                          <span className="min-w-0 flex-1 truncate">
                            {t.title}
                            {t.grievance_ref ? (
                              <span className="ml-1 font-mono text-[10px] text-[var(--ls-muted)]">
                                {t.grievance_ref}
                              </span>
                            ) : null}
                          </span>
                        </button>
                      )
                    })
                  )}
                </div>

                <div className="border-t border-[var(--ls-divider)] p-2 space-y-1">
                  {(
                    [
                      ['work_delegation', 'AI Work Items'],
                      ['knowledge', 'Knowledge Base'],
                      ['email_inbox', 'Department Mail'],
                    ] as const
                  ).map(([tabKey, label]) => (
                    <button
                      key={tabKey}
                      type="button"
                      onClick={() => setActiveTab(tabKey)}
                      className="flex h-8 w-full items-center justify-between rounded-md px-2.5 text-left text-xs text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface)]"
                    >
                      <span>{label}</span>
                      <ArrowRight size={13} strokeWidth={1.75} aria-hidden="true" className="shrink-0 text-[var(--ls-muted)]" />
                    </button>
                  ))}
                </div>
              </aside>
            )}

            {/* CENTRE: Spacious Conversational Workspace + Sticky Composer */}
            <div className="flex min-w-0 flex-1 flex-col bg-[var(--ls-surface)]">
              <header className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-[var(--ls-divider)] px-4">
                <div className="flex min-w-0 flex-1 items-center gap-2">
                  <button
                    type="button"
                    aria-label={historyOpen ? 'Hide chat history' : 'Show chat history'}
                    onClick={() => setHistoryOpen((v) => !v)}
                    className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[var(--ls-radius-button)] border border-[var(--ls-border)] text-[var(--ls-ink-secondary)] ls-transition-color hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]"
                  >
                    <PanelLeft size={16} strokeWidth={1.75} aria-hidden="true" />
                  </button>
                  <span className="min-w-0 truncate text-sm font-semibold text-[var(--ls-ink)]">
                    {activeDepartmentView.employee_name}
                  </span>
                  <span className="shrink-0">
                    <StatusBadge
                      label={`v${activeDepartmentView.published_revision_number}`}
                      tone="success"
                    />
                  </span>
                  <span className="shrink-0 font-mono text-[11px] text-[var(--ls-muted)]">
                    {activeDepartmentView.source_department_id}
                  </span>
                  {healthBadge && (
                    <span className="shrink-0">
                      <StatusBadge label={healthBadge.label} tone={healthBadge.tone} />
                    </span>
                  )}
                  {grievanceRefInput.trim() && (
                    <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2.5 py-0.5 text-[11px] text-[var(--ls-ink)]">
                      <button
                        type="button"
                        onClick={() => openGrievance(grievanceRefInput.trim())}
                        className="font-mono hover:underline"
                      >
                        {grievanceRefInput.trim()}
                      </button>
                      <button
                        type="button"
                        aria-label="Clear case context"
                        onClick={() => setGrievanceRefInput('')}
                        className="text-[var(--ls-muted)] hover:text-[var(--ls-ink)]"
                      >
                        ×
                      </button>
                    </span>
                  )}
                </div>

                <div className="flex shrink-0 items-center gap-2">
                  {/* Only show department picker if officer has multiple authorized assignments */}
                  {data && data.staff_departments.length > 1 && (
                    <select
                      id="officer-dept-select"
                      aria-label="Authorized Department"
                      value={activeDepartmentView.department_id}
                      onChange={(e) => void handleDepartmentChange(e.target.value)}
                      className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs text-[var(--ls-ink)]"
                    >
                      {data.staff_departments.map((d) => (
                        <option key={d.department_id} value={d.department_id}>
                          {d.department_name} ({d.source_department_id})
                        </option>
                      ))}
                    </select>
                  )}
                  <button
                    type="button"
                    onClick={() => setInspectorOpen((v) => !v)}
                    className="h-8 shrink-0 whitespace-nowrap rounded-md border border-[var(--ls-divider)] px-2.5 text-xs font-medium text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-subtle)]"
                  >
                    {inspectorOpen
                      ? 'Hide panel'
                      : `Signals (${pendingApprovals.length + attentionCount})`}
                  </button>
                </div>
              </header>

              {historyError && (
                <div className="px-6 pt-3">
                  <InlineNotice
                    tone="warning"
                    title="Conversation history unavailable"
                    description={historyError}
                    actionLabel="Retry"
                    onAction={() => void loadThreadsForDepartment(activeDepartmentView.department_id)}
                  />
                </div>
              )}

              {chatError && (
                <div className="px-6 pt-3">
                  <InlineNotice tone="danger" title="AI Employee run error" description={chatError} />
                </div>
              )}

              <div
                className="flex-1 overflow-y-auto"
                aria-label={`Consult ${activeDepartmentView.employee_name}`}
              >
                <h2 className="sr-only">Consult {activeDepartmentView.employee_name}</h2>
                <div className="mx-auto flex w-full max-w-3xl flex-col gap-5 px-6 py-6">
                  {threadsLoading && !threadDetail ? (
                    <p className="text-sm text-[var(--ls-muted)]">Loading conversation…</p>
                  ) : threadDetail && threadDetail.messages.length > 0 ? (
                    threadDetail.messages.map((msg) => {
                      const isOfficer = msg.role === 'officer'
                      const toolCount = msg.tool_calls_summary?.length ?? 0
                      const toolsExpanded = Boolean(expandedToolsByMsg[msg.id])
                      return isOfficer ? (
                        <div key={msg.id} className="flex justify-end">
                          <div className="max-w-[78%] rounded-2xl bg-[var(--ls-surface-subtle)] px-4 py-3 text-[15px] leading-relaxed text-[var(--ls-ink)]">
                            <p className="whitespace-pre-wrap">{msg.content}</p>
                            <p className="mt-1 text-right text-[11px] text-[var(--ls-muted)]">
                              {new Date(msg.created_at).toLocaleTimeString()}
                            </p>
                          </div>
                        </div>
                      ) : (
                        <article
                          key={msg.id}
                          className="space-y-2.5 rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]/40 px-4 py-3.5 text-[13.5px] leading-relaxed text-[var(--ls-ink)]"
                        >
                          <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--ls-muted)]">
                            <span className="font-semibold text-[var(--ls-ink)]">
                              {activeDepartmentView.employee_name}
                            </span>
                            <span>{new Date(msg.created_at).toLocaleTimeString()}</span>
                            {toolCount > 0 && (
                              <button
                                type="button"
                                onClick={() =>
                                  setExpandedToolsByMsg((prev) => ({
                                    ...prev,
                                    [msg.id]: !prev[msg.id],
                                  }))
                                }
                                className="rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2 py-0.5 text-[10.5px] font-medium text-[var(--ls-ink-secondary)] hover:text-[var(--ls-ink)]"
                              >
                                {toolsExpanded ? 'Hide tools' : `${toolCount} tool${toolCount === 1 ? '' : 's'}`}
                              </button>
                            )}
                          </div>
                          {toolsExpanded && toolCount > 0 && (
                            <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-2.5">
                              <ToolActivityList items={msg.tool_calls_summary} />
                            </div>
                          )}
                          <AssistantMarkdown content={msg.content} />
                        </article>
                      )
                    })
                  ) : (
                    <div className="flex min-h-[340px] flex-col items-center justify-center text-center">
                      <h2 className="text-xl font-medium tracking-[-0.01em] text-[var(--ls-ink)]">
                        Review {activeDepartmentView.department_name} with AI
                      </h2>
                      <p className="mt-2 max-w-md text-sm text-[var(--ls-muted)]">
                        Strictly scoped to your authorized department and talukas. Status changes, assignments, and external outreach require approval.
                      </p>
                      <div className="mt-4 flex max-w-xl flex-wrap justify-center gap-2">
                        {STARTER_PROMPTS.map((prompt) => (
                          <button
                            key={prompt}
                            type="button"
                            onClick={() => void sendPromptText(prompt)}
                            className="rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3.5 py-1.5 text-xs font-medium text-[var(--ls-ink-secondary)] transition hover:border-[var(--ls-ink-secondary)] hover:text-[var(--ls-ink)]"
                          >
                            {prompt}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                  <div ref={messagesEndRef} />
                </div>
              </div>

              {/* Sticky bottom composer */}
              <div className="shrink-0 border-t border-[var(--ls-divider)] bg-[var(--ls-surface)] px-4 py-2.5">
                <form
                  onSubmit={(e) => void handleSendMessage(e)}
                  className="mx-auto max-w-3xl space-y-1.5"
                >
                  <div className="flex items-center gap-2 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3 py-1.5 focus-within:border-[var(--ls-ink-secondary)]">
                    <textarea
                      aria-label="Ask department AI employee"
                      rows={1}
                      value={composerText}
                      onChange={(e) => setComposerText(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && !e.shiftKey) {
                          e.preventDefault()
                          void sendPromptText(composerText)
                        }
                      }}
                      placeholder={
                        grievanceRefInput.trim()
                          ? `Ask about ${grievanceRefInput.trim()}…`
                          : 'Ask about cases, hotspots, SLA risks, or policies…'
                      }
                      className="max-h-28 min-h-[34px] flex-1 resize-none overflow-y-auto bg-transparent py-1.5 text-[13.5px] leading-5 text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)] focus:outline-none"
                    />
                    <Button
                      type="submit"
                      size="sm"
                      aria-label="Ask AI Employee"
                      loading={sendingMessage}
                      disabled={!composerText.trim()}
                    >
                      Send
                    </Button>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-[11px] text-[var(--ls-muted)]">
                    <span>Read-only AI · Approvals required for actions</span>
                    {!grievanceRefInput.trim() && (
                      <input
                        id="officer-grievance-ref"
                        type="text"
                        aria-label="Grievance Ref (optional)"
                        placeholder="Case ref (optional)"
                        value={grievanceRefInput}
                        onChange={(e) => setGrievanceRefInput(e.target.value)}
                        className="w-36 rounded border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2 py-0.5 font-mono text-[11px] text-[var(--ls-ink)]"
                      />
                    )}
                  </div>
                </form>
              </div>
            </div>

            {/* RIGHT: Collapsible Tabbed Signals Inspector (NO long scrolling) */}
            {inspectorOpen && (
              <aside
                aria-label="Activity and signals panel"
                className="flex w-[340px] shrink-0 flex-col border-l border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]"
              >
                <div className="flex h-12 shrink-0 items-center justify-between border-b border-[var(--ls-divider)] px-3">
                  <div className="flex items-center gap-1" role="tablist" aria-label="Inspector tabs">
                    {(
                      [
                        ['activity', 'Activity'],
                        ['queue', `Queue (${queueItems.length})`],
                        ['approvals', `Approvals (${pendingApprovals.length})`],
                        ['scope', 'Scope'],
                      ] as const
                    ).map(([key, label]) => (
                      <button
                        key={key}
                        type="button"
                        role="tab"
                        aria-selected={inspectorTab === key}
                        onClick={() => setInspectorTab(key)}
                        className={`rounded-md px-2 py-1 text-[11px] font-medium transition ${
                          inspectorTab === key
                            ? 'bg-[var(--ls-surface)] text-[var(--ls-ink)] shadow-[0_0_0_1px_var(--ls-divider)]'
                            : 'text-[var(--ls-muted)] hover:text-[var(--ls-ink)]'
                        }`}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                  <button
                    type="button"
                    aria-label="Close signals panel"
                    onClick={() => setInspectorOpen(false)}
                    className="rounded px-1.5 py-0.5 text-sm text-[var(--ls-muted)] hover:text-[var(--ls-ink)]"
                  >
                    ×
                  </button>
                </div>

                <div className="flex-1 overflow-y-auto overflow-x-hidden p-3 space-y-3 text-xs">
                  {inspectorTab === 'activity' && (
                    <RunActivityPanel
                      runs={threadDetail?.runs ?? []}
                      executionEvents={threadDetail?.execution_events ?? []}
                      refreshing={refreshingDetail}
                      resumingRunId={resumingRunId}
                      onRefresh={() => void handleRefreshDetail()}
                      onResumeRun={(runId) => void handleResumeRun(runId)}
                    />
                  )}

                  {inspectorTab === 'queue' && (
                    <div className="space-y-2">
                      {signalsLoading && queueItems.length === 0 ? (
                        <p className="text-[var(--ls-muted)]">Loading work queue…</p>
                      ) : queueItems.length === 0 ? (
                        <p className="rounded-lg border border-dashed border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-[var(--ls-muted)]">
                          No department AI work items recorded yet.
                        </p>
                      ) : (
                        queueItems.map((wi) => (
                          <div
                            key={wi.work_item.id}
                            className="space-y-1 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="truncate font-medium text-[var(--ls-ink)]">
                                {wi.work_item.safe_summary || wi.tracking_ref || wi.work_item.grievance_id}
                              </span>
                              <StatusBadge
                                label={String(wi.work_item.status || 'OPEN')}
                                tone={
                                  String(wi.work_item.status || '').toUpperCase().includes('FAIL') ||
                                  String(wi.work_item.status || '').toUpperCase().includes('BLOCK')
                                    ? 'danger'
                                    : String(wi.work_item.status || '').toUpperCase().includes('WAIT') ||
                                        String(wi.work_item.status || '').toUpperCase().includes('APPROV')
                                      ? 'warning'
                                      : 'neutral'
                                }
                              />
                            </div>
                            {(wi.tracking_ref || wi.work_item.grievance_id) && (
                              <button
                                type="button"
                                onClick={() =>
                                  openGrievance(wi.tracking_ref || wi.work_item.grievance_id)
                                }
                                className="font-mono text-[11px] text-[var(--ls-brand)] hover:underline"
                              >
                                {wi.tracking_ref || wi.work_item.grievance_id.slice(0, 8)} →
                              </button>
                            )}
                          </div>
                        ))
                      )}
                    </div>
                  )}

                  {inspectorTab === 'approvals' && (
                    <div className="space-y-2">
                      {pendingApprovals.length === 0 ? (
                        <p className="rounded-lg border border-dashed border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-[var(--ls-muted)]">
                          No pending approvals right now.
                        </p>
                      ) : (
                        pendingApprovals.map((ap) => (
                          <div
                            key={ap.id}
                            className="space-y-1.5 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-semibold text-[var(--ls-ink)]">
                                {ap.action_type}
                              </span>
                              <StatusBadge label="PENDING" tone="warning" />
                            </div>
                            <p className="text-[11px] text-[var(--ls-muted)]">{ap.rationale}</p>
                            {ap.tracking_ref && (
                              <button
                                type="button"
                                onClick={() => openGrievance(ap.tracking_ref!)}
                                className="font-mono text-[11px] text-[var(--ls-brand)] hover:underline"
                              >
                                Review {ap.tracking_ref} →
                              </button>
                            )}
                          </div>
                        ))
                      )}
                    </div>
                  )}

                  {inspectorTab === 'scope' && (
                    <div className="space-y-3">
                      <div className="space-y-1.5">
                        <h3 className="font-semibold text-[var(--ls-ink)]">
                          Authorized Tools ({implementedToolGrants.length})
                        </h3>
                        <ul className="space-y-1">
                          {implementedToolGrants.map((g) => (
                            <li
                              key={g.tool_name}
                              className="flex items-center justify-between gap-2 rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                            >
                              <span className="truncate font-medium text-[var(--ls-ink)]">
                                {g.display_name}
                              </span>
                              <StatusBadge
                                label={g.requires_human_approval ? 'Approval' : 'Read'}
                                tone={g.requires_human_approval ? 'warning' : 'success'}
                              />
                            </li>
                          ))}
                        </ul>
                      </div>
                      <div className="space-y-1.5">
                        <h3 className="font-semibold text-[var(--ls-ink)]">
                          Connections ({activeDepartmentView.configured_connections.length})
                        </h3>
                        {activeDepartmentView.configured_connections.length > 0 ? (
                          <ul className="space-y-1">
                            {activeDepartmentView.configured_connections.map((c) => (
                              <li
                                key={c.connector_key}
                                className="flex items-center justify-between gap-2 rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                              >
                                <span className="truncate">{c.display_name}</span>
                                <StatusBadge
                                  label={c.verification_status === 'verified' ? 'Verified' : 'Unverified'}
                                  tone={c.verification_status === 'verified' ? 'success' : 'warning'}
                                />
                              </li>
                            ))}
                          </ul>
                        ) : (
                          <p className="text-[var(--ls-muted)]">No external connectors enabled.</p>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              </aside>
            )}
          </div>
        )
      )}
    </WorkspaceShell>
  )
}
