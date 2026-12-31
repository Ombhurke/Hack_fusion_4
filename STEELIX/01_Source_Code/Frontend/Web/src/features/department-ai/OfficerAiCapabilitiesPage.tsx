import { useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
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
import {
  IconChevronLeft,
  IconChevronRight,
  IconList,
  IconMail,
  IconSearch,
  IconSparkles,
} from '../officer-portal/officerQueueVisuals'
import { VISUAL_COLORS } from '../officer-portal/officerVisualTokens'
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

const TONE_COLORS: Record<BadgeTone, string> = {
  success: VISUAL_COLORS.good,
  warning: VISUAL_COLORS.soon,
  danger: VISUAL_COLORS.late,
  info: VISUAL_COLORS.brand,
  neutral: VISUAL_COLORS.none,
}

/** QUEUED_FOR_EMPLOYEE -> Queued for employee. Display only. */
function plain(raw: string): string {
  const text = raw.replaceAll('_', ' ').toLowerCase()
  return text.charAt(0).toUpperCase() + text.slice(1)
}

function workItemTone(raw: string): BadgeTone {
  const status = raw.toUpperCase()
  if (status.includes('FAIL') || status.includes('BLOCK')) return 'danger'
  if (status.includes('WAIT') || status.includes('APPROV')) return 'warning'
  if (status.includes('COMPLETE')) return 'success'
  return 'neutral'
}

const Dot = ({ tone }: { tone: BadgeTone }) => (
  <span aria-hidden="true" className="h-2 w-2 shrink-0 rounded-full" style={{ background: TONE_COLORS[tone] }} />
)

const LONG_ANSWER = 1400

/** Long answers open folded, so the conversation stays easy to scan. Nothing is removed. */
function FoldedAnswer({ content }: { content: string }) {
  const [open, setOpen] = useState(false)
  if (content.length <= LONG_ANSWER) return <AssistantMarkdown content={content} />
  return (
    <div>
      <div className={open ? '' : '-ml-2 max-h-[380px] overflow-hidden pl-2 [mask-image:linear-gradient(#000_78%,transparent)]'}>
        <AssistantMarkdown content={content} />
      </div>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="mt-2 rounded-lg px-3 py-1.5 -ml-3 text-sm font-semibold text-[var(--ls-brand)] transition-colors hover:bg-[var(--ls-surface-subtle)]"
      >
        {open ? 'Show less' : 'Show full answer'}
      </button>
    </div>
  )
}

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
            <Button
              size="sm"
              variant="ghost"
              leadingIcon={<IconChevronLeft className="h-4 w-4" />}
              onClick={() => setActiveTab('assistant')}
            >
              Back to AI Employee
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
            <Button
              size="sm"
              variant="ghost"
              leadingIcon={<IconChevronLeft className="h-4 w-4" />}
              onClick={() => setActiveTab('assistant')}
            >
              Back to AI Employee
            </Button>
          </div>
          <DepartmentWorkItemsPanel onOpenGrievance={openGrievance} />
        </div>
      )}

      {!loading && !error && activeTab === 'knowledge' && activeDepartmentView && (
        <div className="space-y-4">
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant="ghost"
              leadingIcon={<IconChevronLeft className="h-4 w-4" />}
              onClick={() => setActiveTab('assistant')}
            >
              Back to AI Employee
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
            className="ls-panel relative flex h-[calc(100vh-148px)] min-h-[580px] overflow-hidden rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)]"
          >
            {/* LEFT: Collapsible Saved Chats & View Switcher */}
            {historyOpen && (
              <aside
                aria-label="Conversation history"
                className="flex w-60 shrink-0 flex-col border-r border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]/50 max-lg:absolute max-lg:inset-y-0 max-lg:left-0 max-lg:z-20 max-lg:bg-[var(--ls-surface)] max-lg:shadow-xl"
              >
                <div className="p-3">
                  <button
                    type="button"
                    onClick={handleNewChat}
                    className="flex h-10 w-full items-center justify-center rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 text-sm font-semibold text-[var(--ls-brand)] transition-colors hover:bg-[var(--ls-hover)]"
                  >
                    + New chat
                  </button>
                </div>

                <div className="flex-1 space-y-0.5 overflow-y-auto px-2">
                  {threadsLoading && threads.length === 0 ? (
                    <p className="px-3 py-3 text-sm text-[var(--ls-muted)]">Loading chats…</p>
                  ) : threads.length === 0 ? (
                    <p className="px-3 py-3 text-sm text-[var(--ls-muted)]">
                      No saved chats yet. Ask a question to start one.
                    </p>
                  ) : (
                    threads.map((t) => {
                      const active = t.id === selectedThreadId
                      return (
                        <button
                          key={t.id}
                          type="button"
                          title={t.title}
                          aria-current={active ? 'true' : undefined}
                          onClick={() => void handleSelectThread(t.id)}
                          className={`block w-full rounded-xl px-3 py-2.5 text-left text-sm transition-colors ${
                            active
                              ? 'bg-[var(--ls-selected)]/70 font-medium text-[var(--ls-ink)]'
                              : 'text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)]'
                          }`}
                        >
                          <span className="block truncate">{t.title}</span>
                          {t.grievance_ref ? (
                            <span className="mt-0.5 block truncate text-xs font-normal tabular-nums text-[var(--ls-muted)]">
                              {t.grievance_ref}
                            </span>
                          ) : null}
                        </button>
                      )
                    })
                  )}
                </div>

                <nav aria-label="AI Employee sections" className="space-y-0.5 border-t border-[var(--ls-divider)] p-2">
                  {(
                    [
                      ['work_delegation', 'AI Work Items', IconList],
                      ['knowledge', 'Knowledge Base', IconSearch],
                      ['email_inbox', 'Department Mail', IconMail],
                    ] as const
                  ).map(([tabKey, label, Icon]) => (
                    <button
                      key={tabKey}
                      type="button"
                      onClick={() => setActiveTab(tabKey)}
                      className="flex h-10 w-full items-center gap-3 rounded-xl px-3 text-left text-sm text-[var(--ls-ink-secondary)] transition-colors hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]"
                    >
                      <Icon className="h-4 w-4 text-[var(--ls-muted)]" />
                      <span className="flex-1">{label}</span>
                      <IconChevronRight className="h-3.5 w-3.5 text-[var(--ls-muted)]" />
                    </button>
                  ))}
                </nav>
              </aside>
            )}

            {/* CENTRE: Spacious Conversational Workspace + Sticky Composer */}
            <div className="flex min-w-0 flex-1 flex-col bg-[var(--ls-surface)]">
              <header className="flex min-h-16 shrink-0 items-center justify-between gap-3 border-b border-[var(--ls-divider)] px-4">
                <div className="flex min-w-0 flex-1 items-center gap-2">
                  <button
                    type="button"
                    aria-label={historyOpen ? 'Hide chat history' : 'Show chat history'}
                    onClick={() => setHistoryOpen((v) => !v)}
                    className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-[var(--ls-muted)] transition-colors hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]"
                  >
                    <IconList className="h-4 w-4" />
                  </button>
                  <div className="min-w-0">
                    <p className="truncate text-[15px] font-semibold text-[var(--ls-ink)]">
                      {activeDepartmentView.employee_name}
                    </p>
                    <p className="flex items-center gap-3 text-xs text-[var(--ls-muted)]">
                      {healthBadge && (
                        <span className="inline-flex items-center gap-1.5">
                          <Dot tone={healthBadge.tone} />
                          <span>{healthBadge.label}</span>
                        </span>
                      )}
                      <span>{`v${activeDepartmentView.published_revision_number}`}</span>
                      <span>{activeDepartmentView.source_department_id}</span>
                    </p>
                  </div>
                  {grievanceRefInput.trim() && (
                    <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3 py-1 text-xs text-[var(--ls-ink)]">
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
                      className="h-9 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 text-sm text-[var(--ls-ink)]"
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
                    className="h-9 shrink-0 whitespace-nowrap rounded-lg px-3 text-sm font-medium text-[var(--ls-ink-secondary)] transition-colors hover:bg-[var(--ls-hover)]"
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
                <div className="mx-auto flex w-full max-w-3xl flex-col gap-7 px-6 py-8">
                  {threadsLoading && !threadDetail ? (
                    <p className="text-sm text-[var(--ls-muted)]">Loading conversation…</p>
                  ) : threadDetail && threadDetail.messages.length > 0 ? (
                    threadDetail.messages.map((msg) => {
                      const isOfficer = msg.role === 'officer'
                      const toolCount = msg.tool_calls_summary?.length ?? 0
                      const toolsExpanded = Boolean(expandedToolsByMsg[msg.id])
                      return isOfficer ? (
                        <div key={msg.id} className="flex justify-end">
                          <div className="max-w-[78%] rounded-2xl rounded-br-md bg-[var(--ls-brand)] px-4 py-3 text-[15px] leading-relaxed text-[var(--ls-on-brand)]">
                            <p className="whitespace-pre-wrap">{msg.content}</p>
                            <p className="mt-1 text-right text-[11px] opacity-75">
                              {new Date(msg.created_at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}
                            </p>
                          </div>
                        </div>
                      ) : (
                        <article
                          key={msg.id}
                          className="flex gap-3.5 text-[15px] leading-relaxed text-[var(--ls-ink)]"
                        >
                          <span aria-hidden="true" className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[var(--ls-selected)] text-[var(--ls-brand)]">
                            <IconSparkles className="h-4 w-4" />
                          </span>
                          <div className="min-w-0 flex-1 space-y-3">
                          <div className="flex min-h-8 flex-wrap items-center gap-3 text-xs text-[var(--ls-muted)]">
                            <span>{new Date(msg.created_at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}</span>
                            {toolCount > 0 && (
                              <button
                                type="button"
                                aria-expanded={toolsExpanded}
                                onClick={() =>
                                  setExpandedToolsByMsg((prev) => ({
                                    ...prev,
                                    [msg.id]: !prev[msg.id],
                                  }))
                                }
                                className="font-medium text-[var(--ls-brand)] hover:underline"
                              >
                                {toolsExpanded ? 'Hide tools' : `${toolCount} tool${toolCount === 1 ? '' : 's'} used`}
                              </button>
                            )}
                          </div>
                          {toolsExpanded && toolCount > 0 && (
                            <div className="rounded-xl bg-[var(--ls-surface-subtle)]/60 p-3">
                              <ToolActivityList items={msg.tool_calls_summary} />
                            </div>
                          )}
                          <FoldedAnswer content={msg.content} />
                          </div>
                        </article>
                      )
                    })
                  ) : (
                    <div className="flex min-h-[340px] flex-col items-center justify-center text-center">
                      <h2 className="ls-serif text-[28px] font-semibold tracking-tight text-[var(--ls-ink)]">
                        Review {activeDepartmentView.department_name} with AI
                      </h2>
                      <p className="mt-2 max-w-md text-sm text-[var(--ls-muted)]">
                        It sees only your department and talukas. Status changes, assignments and messages need your approval.
                      </p>
                      <div className="mt-4 flex max-w-xl flex-wrap justify-center gap-2">
                        {STARTER_PROMPTS.map((prompt) => (
                          <button
                            key={prompt}
                            type="button"
                            onClick={() => void sendPromptText(prompt)}
                            className="rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-4 py-2 text-sm text-[var(--ls-ink-secondary)] transition-colors hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]"
                          >
                            {prompt}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                  {sendingMessage && (
                    <p role="status" className="flex items-center gap-3 text-sm text-[var(--ls-muted)]">
                      <span aria-hidden="true" className="h-2 w-2 animate-pulse rounded-full bg-[var(--ls-brand)]" />
                      Working on your question…
                    </p>
                  )}
                  <div ref={messagesEndRef} />
                </div>
              </div>

              {/* Sticky bottom composer */}
              <div className="shrink-0 px-4 pb-4">
                <form
                  onSubmit={(e) => void handleSendMessage(e)}
                  className="mx-auto max-w-3xl"
                >
                  <div className="rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 shadow-[0_10px_30px_-18px_rgb(29_91_121/0.35)] transition-colors focus-within:border-[var(--ls-brand)]">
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
                      className="block max-h-36 min-h-9 w-full resize-none overflow-y-auto bg-transparent px-1.5 py-1.5 text-[15px] leading-6 text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)] focus:outline-none"
                    />
                    <div className="mt-1 flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-3 text-xs text-[var(--ls-muted)]">
                        {!grievanceRefInput.trim() && (
                          <input
                            id="officer-grievance-ref"
                            type="text"
                            aria-label="Grievance Ref (optional)"
                            placeholder="Case ref (optional)"
                            value={grievanceRefInput}
                            onChange={(e) => setGrievanceRefInput(e.target.value)}
                            className="h-8 w-40 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 text-xs text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)]"
                          />
                        )}
                        <span className="px-1.5">Read-only. Actions need approval.</span>
                      </div>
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
                  </div>
                </form>
              </div>
            </div>

            {/* RIGHT: Collapsible Tabbed Signals Inspector (NO long scrolling) */}
            {inspectorOpen && (
              <aside
                aria-label="Activity and signals panel"
                className="flex w-[340px] max-w-full shrink-0 flex-col border-l border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]/50 max-lg:absolute max-lg:inset-y-0 max-lg:right-0 max-lg:z-20 max-lg:bg-[var(--ls-surface)] max-lg:shadow-xl"
              >
                <div className="flex min-h-16 shrink-0 items-center justify-between border-b border-[var(--ls-divider)] pl-4 pr-2">
                  <div className="flex items-center gap-4 self-stretch" role="tablist" aria-label="Inspector tabs">
                    {(
                      [
                        ['activity', 'Activity', 0],
                        ['queue', 'Queue', queueItems.length],
                        ['approvals', 'Approvals', pendingApprovals.length],
                        ['scope', 'Scope', 0],
                      ] as const
                    ).map(([key, label, count]) => (
                      <button
                        key={key}
                        type="button"
                        role="tab"
                        aria-selected={inspectorTab === key}
                        onClick={() => setInspectorTab(key)}
                        className={`-mb-px border-b-2 text-sm font-medium transition-colors ${
                          inspectorTab === key
                            ? 'border-[var(--ls-brand)] text-[var(--ls-brand)]'
                            : 'border-transparent text-[var(--ls-muted)] hover:text-[var(--ls-ink)]'
                        }`}
                      >
                        {label}
                        {count > 0 ? <span className="ml-1 text-xs tabular-nums opacity-80">{count}</span> : null}
                      </button>
                    ))}
                  </div>
                  <button
                    type="button"
                    aria-label="Close signals panel"
                    onClick={() => setInspectorOpen(false)}
                    className="flex h-9 w-9 items-center justify-center rounded-lg text-lg text-[var(--ls-muted)] transition-colors hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]"
                  >
                    ×
                  </button>
                </div>

                <div className="flex-1 overflow-y-auto overflow-x-hidden px-4 py-4 text-sm">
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
                    <div className="divide-y divide-[var(--ls-divider)]">
                      {signalsLoading && queueItems.length === 0 ? (
                        <p className="text-[var(--ls-muted)]">Loading work queue…</p>
                      ) : queueItems.length === 0 ? (
                        <p className="text-[var(--ls-muted)]">No AI work items yet.</p>
                      ) : (
                        queueItems.map((wi) => {
                          const status = String(wi.work_item.status || 'OPEN')
                          return (
                            <div key={wi.work_item.id} className="py-3.5 first:pt-0">
                              <p className="line-clamp-2 font-medium text-[var(--ls-ink)]">
                                {wi.work_item.safe_summary || wi.tracking_ref || wi.work_item.grievance_id}
                              </p>
                              <p className="mt-1 flex items-center gap-2 text-xs text-[var(--ls-muted)]">
                                <Dot tone={workItemTone(status)} />
                                {plain(status)}
                              </p>
                              {(wi.tracking_ref || wi.work_item.grievance_id) && (
                                <button
                                  type="button"
                                  onClick={() => openGrievance(wi.tracking_ref || wi.work_item.grievance_id)}
                                  className="mt-1.5 text-xs font-semibold tabular-nums text-[var(--ls-brand)] hover:underline"
                                >
                                  Open {wi.tracking_ref || wi.work_item.grievance_id.slice(0, 8)}
                                </button>
                              )}
                            </div>
                          )
                        })
                      )}
                    </div>
                  )}

                  {inspectorTab === 'approvals' && (
                    <div className="divide-y divide-[var(--ls-divider)]">
                      {pendingApprovals.length === 0 ? (
                        <p className="text-[var(--ls-muted)]">Nothing is waiting for approval.</p>
                      ) : (
                        pendingApprovals.map((ap) => (
                          <div key={ap.id} className="py-3.5 first:pt-0">
                            <p className="flex items-center gap-2 font-medium text-[var(--ls-ink)]">
                              <Dot tone="warning" />
                              {plain(ap.action_type)}
                            </p>
                            <p className="mt-1 text-xs leading-relaxed text-[var(--ls-muted)]">{ap.rationale}</p>
                            {ap.tracking_ref && (
                              <button type="button" onClick={() => openGrievance(ap.tracking_ref!)} className="mt-1.5 text-xs font-semibold tabular-nums text-[var(--ls-brand)] hover:underline">
                                Review {ap.tracking_ref}
                              </button>
                            )}
                          </div>
                        ))
                      )}
                    </div>
                  )}

                  {inspectorTab === 'scope' && (
                    <div className="space-y-6">
                      {(
                        [
                          ['Works on its own', implementedToolGrants.filter((g) => !g.requires_human_approval), 'success'],
                          ['Needs your approval', implementedToolGrants.filter((g) => g.requires_human_approval), 'warning'],
                        ] as const
                      ).map(([heading, grants, tone]) =>
                        grants.length > 0 ? (
                          <section key={heading}>
                            <h3 className="flex items-center gap-2 font-semibold text-[var(--ls-ink)]">
                              <Dot tone={tone} />
                              {heading}
                              <span className="text-xs font-medium text-[var(--ls-muted)]">{grants.length}</span>
                            </h3>
                            <ul className="mt-2 space-y-1.5 pl-4">
                              {grants.map((g) => (
                                <li key={g.tool_name} className="text-[var(--ls-ink-secondary)]">{g.display_name}</li>
                              ))}
                            </ul>
                          </section>
                        ) : null,
                      )}
                      <section>
                        <h3 className="font-semibold text-[var(--ls-ink)]">Connections</h3>
                        {activeDepartmentView.configured_connections.length > 0 ? (
                          <ul className="mt-2 space-y-1.5">
                            {activeDepartmentView.configured_connections.map((c) => (
                              <li key={c.connector_key} className="flex items-center justify-between gap-3">
                                <span className="truncate text-[var(--ls-ink-secondary)]">{c.display_name}</span>
                                <span className="inline-flex items-center gap-1.5 text-xs text-[var(--ls-muted)]">
                                  <Dot tone={c.verification_status === 'verified' ? 'success' : 'warning'} />
                                  {c.verification_status === 'verified' ? 'Verified' : 'Unverified'}
                                </span>
                              </li>
                            ))}
                          </ul>
                        ) : (
                          <p className="mt-1 text-[var(--ls-muted)]">None connected.</p>
                        )}
                      </section>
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
