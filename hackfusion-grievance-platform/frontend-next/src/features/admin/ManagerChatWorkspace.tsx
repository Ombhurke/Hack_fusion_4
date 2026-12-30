'use client'
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Button, StatusBadge } from '../../components/ui'
import { featureAuthFetch } from '../sharedAuthFetch'
import { ManagerUiBlocks } from './ManagerUiBlocks'

export interface ChatToolMeta {
  name: string
  group: 'employee' | 'operations' | 'policy'
  mode: 'read_only' | 'proposal_only'
  description: string
}

export interface ChatToolCallRecord {
  turn_id?: string
  call_id?: string
  tool_name: string
  tool_mode?: string
  arguments?: Record<string, unknown>
  outcome: 'SUCCEEDED' | 'FAILED' | 'BLOCKED' | 'DENIED'
  duration_ms?: number
  source_refs?: string[]
  result_preview?: Record<string, unknown>
  occurred_at?: string
}

export interface ChatAmbiguousCandidate {
  department_id: string
  source_department_id: string
  department_name: string
}

export interface ChatRecoveryProposal {
  proposal_id: string
  operation: string
  incident_id?: string | null
  target_id?: string | null
  reason: string
  executed: boolean
  requires_admin_approval: boolean
  approval_endpoint?: string
}

export interface ChatMessageRecord {
  turn_id: string
  role: 'user' | 'assistant'
  status?: 'completed' | 'needs_clarification' | 'blocked' | 'cancelled' | 'error'
  error_code?: string | null
  content: string
  selected_department_id?: string | null
  referenced_proposal_ids?: string[]
  recovery_proposals?: ChatRecoveryProposal[]
  ambiguous_candidates?: ChatAmbiguousCandidate[]
  tool_calls_count?: number
  ui_blocks?: Array<Record<string, unknown>>
  model_method?: string
  occurred_at?: string
}

export interface ChatSessionSummary {
  session_id: string
  title: string
  selected_department_id: string | null
  message_count: number
  created_at: string
  updated_at: string
}

export interface ChatDepartmentOption {
  department_id: string
  source_department_id: string
  department_name: string
  action: 'CREATE' | 'DIFF' | 'NOOP'
  taluka_scope_count: number
  base_category_ids: string[]
  local_rule_override_count: number
  previous_revision?: number | null
  knowledge_memory?: {
    knowledge_status: string
    knowledge_sources: string[]
    memory_total: number
    memory_approved: number
    memory_pending: number
  }
  communication_bindings?: {
    gmail_mailbox_status: string
    field_contacts_status: string
    field_contacts_count: number
    whatsapp_channel_status: string
    template_status: string
  }
}

export interface ChatProposalSummary {
  proposal_id: string
  proposal_version?: number
  content_sha256?: string
  action: 'CREATE' | 'DIFF'
  status: 'PENDING' | 'PUBLISHING' | 'APPROVED' | 'REJECTED' | 'FAILED'
  department_id: string
  source_department_id: string
  department_name: string
  manual_edited?: boolean
  published_revision?: number
}

interface ManagerChatWorkspaceProps {
  departments: ChatDepartmentOption[]
  proposals: ChatProposalSummary[]
  policyVersion: string
  onOpenProposal: (proposalId: string) => void
  onProposalsChanged: () => void
  onSwitchToBatch: () => void
}

const SESSION_STORAGE_KEY = 'loksuno.manager_chat.active_session_id'

async function chatFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const res = await featureAuthFetch(path, { ...init, headers })
  if (!res.ok) {
    let msg = `Request failed (HTTP ${res.status}).`
    try {
      const body = (await res.json()) as { detail?: unknown }
      if (typeof body.detail === 'string') msg = body.detail
      else if (body.detail && typeof body.detail === 'object' && 'message' in body.detail) {
        msg = String((body.detail as { message: unknown }).message)
      }
    } catch {
      // keep fallback
    }
    throw new Error(msg)
  }
  return (await res.json()) as T
}

function createTurnUuid(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0
    return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16)
  })
}

function outcomeDotClass(outcome: ChatToolCallRecord['outcome']): string {
  if (outcome === 'SUCCEEDED') return 'bg-emerald-600'
  if (outcome === 'BLOCKED' || outcome === 'DENIED') return 'bg-amber-600'
  return 'bg-red-600'
}

const SidebarIcon: React.FC = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <rect x="3" y="3" width="18" height="18" rx="2" />
    <path d="M9 3v18" />
  </svg>
)

const PlusIcon: React.FC = () => (
  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" aria-hidden="true">
    <path d="M12 5v14M5 12h14" />
  </svg>
)

const SendIcon: React.FC = () => (
  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 19V5M5 12l7-7 7 7" />
  </svg>
)

export const ManagerChatWorkspace: React.FC<ManagerChatWorkspaceProps> = ({
  departments,
  proposals,
  policyVersion,
  onOpenProposal,
  onProposalsChanged,
  onSwitchToBatch,
}) => {
  const [sessions, setSessions] = useState<ChatSessionSummary[]>([])
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null)
  const [resolvedDeptId, setResolvedDeptId] = useState<string>('')
  const [messages, setMessages] = useState<ChatMessageRecord[]>([])
  const [toolCalls, setToolCalls] = useState<ChatToolCallRecord[]>([])
  const [referencedProposalIds, setReferencedProposalIds] = useState<string[]>([])
  const [toolsMeta, setToolsMeta] = useState<ChatToolMeta[]>([])

  const [historyOpen, setHistoryOpen] = useState(true)
  const [previewDismissed, setPreviewDismissed] = useState(false)
  const [toolsOpen, setToolsOpen] = useState(false)
  const [expandedToolSummaries, setExpandedToolSummaries] = useState<Record<string, boolean>>({})

  const [draftInput, setDraftInput] = useState('')
  const [sending, setSending] = useState(false)
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null)
  const [errorText, setErrorText] = useState<string | null>(null)
  const [loadingSession, setLoadingSession] = useState(false)
  const [lastFailedPrompt, setLastFailedPrompt] = useState<string | null>(null)

  const scrollEndRef = useRef<HTMLDivElement | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  const loadSessionDetail = useCallback(async (sessionId: string) => {
    setLoadingSession(true)
    setErrorText(null)
    setPreviewDismissed(false)
    try {
      const detail = await chatFetch<{
        session_id: string
        selected_department_id: string | null
        messages: ChatMessageRecord[]
        tool_calls: ChatToolCallRecord[]
        referenced_proposal_ids: string[]
      }>(`/officer/operations/manager/chat/sessions/${sessionId}`)
      setActiveSessionId(detail.session_id)
      setResolvedDeptId(detail.selected_department_id ?? '')
      setMessages(detail.messages ?? [])
      setToolCalls(detail.tool_calls ?? [])
      setReferencedProposalIds(detail.referenced_proposal_ids ?? [])
      try {
        window.sessionStorage.setItem(SESSION_STORAGE_KEY, detail.session_id)
      } catch {
        // ignore storage errors
      }
    } catch (err) {
      setErrorText(err instanceof Error ? err.message : 'Could not load chat session.')
    } finally {
      setLoadingSession(false)
    }
  }, [])

  const createNewSession = useCallback(
    async (deptId?: string, initialTitle?: string) => {
      setErrorText(null)
      setPreviewDismissed(false)
      try {
        const created = await chatFetch<{
          session_id: string
          title: string
          selected_department_id: string | null
        }>('/officer/operations/manager/chat/sessions', {
          method: 'POST',
          body: JSON.stringify({
            title: initialTitle?.slice(0, 60) || 'New chat',
            selected_department_id: deptId || null,
          }),
        })
        const listRes = await chatFetch<{ items: ChatSessionSummary[] }>(
          '/officer/operations/manager/chat/sessions',
        )
        setSessions(listRes.items ?? [])
        setActiveSessionId(created.session_id)
        setResolvedDeptId(created.selected_department_id ?? '')
        setMessages([])
        setToolCalls([])
        setReferencedProposalIds([])
        try {
          window.sessionStorage.setItem(SESSION_STORAGE_KEY, created.session_id)
        } catch {
          // ignore
        }
        return created.session_id
      } catch (err) {
        setErrorText(err instanceof Error ? err.message : 'Unable to start a chat session.')
        return null
      }
    },
    [],
  )

  useEffect(() => {
    let mounted = true
    const boot = async () => {
      try {
        const [sessRes, toolRes] = await Promise.all([
          chatFetch<{ items: ChatSessionSummary[] }>('/officer/operations/manager/chat/sessions'),
          chatFetch<{ tools: ChatToolMeta[] }>('/officer/operations/manager/chat/tools'),
        ])
        if (!mounted) return
        const items = sessRes.items ?? []
        setSessions(items)
        setToolsMeta(toolRes.tools ?? [])

        let storedId: string | null = null
        try {
          storedId = window.sessionStorage.getItem(SESSION_STORAGE_KEY)
        } catch {
          storedId = null
        }
        const preferred =
          (storedId && items.some((s) => s.session_id === storedId) ? storedId : null) ??
          items[0]?.session_id ??
          null
        if (preferred) {
          await loadSessionDetail(preferred)
        }
      } catch (err) {
        if (!mounted) return
        setErrorText(err instanceof Error ? err.message : 'Manager chat unavailable.')
      }
    }
    void boot()
    return () => {
      mounted = false
    }
  }, [loadSessionDetail])

  useEffect(() => {
    if (scrollEndRef.current && typeof scrollEndRef.current.scrollIntoView === 'function') {
      scrollEndRef.current.scrollIntoView({ behavior: 'smooth', block: 'end' })
    }
  }, [messages.length])

  const updateSessionContext = async (nextDeptId: string) => {
    setResolvedDeptId(nextDeptId)
    if (!activeSessionId) return
    try {
      await chatFetch(`/officer/operations/manager/chat/sessions/${activeSessionId}/context`, {
        method: 'PATCH',
        body: JSON.stringify({ selected_department_id: nextDeptId || null }),
      })
    } catch {
      // keep UI responsive without interrupting chat
    }
  }

  const sendPrompt = async (promptText: string, overrideDeptId?: string) => {
    const clean = promptText.trim()
    if (!clean || sending) return
    setErrorText(null)
    setLastFailedPrompt(null)

    let targetSessionId = activeSessionId
    if (!targetSessionId) {
      targetSessionId = await createNewSession(overrideDeptId, clean)
      if (!targetSessionId) return
    }

    const turnId = createTurnUuid()
    const deptForTurn = overrideDeptId !== undefined ? overrideDeptId : resolvedDeptId
    const optimisticUser: ChatMessageRecord = {
      turn_id: turnId,
      role: 'user',
      content: clean,
      selected_department_id: deptForTurn || null,
      occurred_at: new Date().toISOString(),
    }
    setMessages((prev) => [...prev, optimisticUser])
    setDraftInput('')
    setSending(true)
    setActiveTurnId(turnId)

    const controller = new AbortController()
    abortRef.current = controller
    try {
      const res = await chatFetch<{
        session_id: string
        turn_id: string
        message: ChatMessageRecord
        tool_calls: ChatToolCallRecord[]
        referenced_proposal_ids: string[]
      }>(`/officer/operations/manager/chat/sessions/${targetSessionId}/messages`, {
        method: 'POST',
        signal: controller.signal,
        body: JSON.stringify({
          content: clean,
          selected_department_id: deptForTurn || null,
          turn_id: turnId,
        }),
      })
      setMessages((prev) => [...prev, res.message])
      if (res.message.selected_department_id) {
        setResolvedDeptId(res.message.selected_department_id)
      }
      if (res.tool_calls?.length) {
        setToolCalls((prev) => [...prev, ...res.tool_calls])
      }
      if (res.referenced_proposal_ids?.length) {
        setPreviewDismissed(false)
        setReferencedProposalIds((prev) =>
          Array.from(new Set([...prev, ...res.referenced_proposal_ids])),
        )
        onProposalsChanged()
      }
      if (res.message.status === 'error') {
        setLastFailedPrompt(clean)
      }
      const listRes = await chatFetch<{ items: ChatSessionSummary[] }>(
        '/officer/operations/manager/chat/sessions',
      )
      setSessions(listRes.items ?? [])
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        setMessages((prev) => [
          ...prev,
          {
            turn_id: turnId,
            role: 'assistant',
            status: 'cancelled',
            content: 'Stopped.',
            occurred_at: new Date().toISOString(),
          },
        ])
      } else {
        setLastFailedPrompt(clean)
        setErrorText(err instanceof Error ? err.message : 'Manager turn failed.')
      }
    } finally {
      setSending(false)
      setActiveTurnId(null)
      abortRef.current = null
    }
  }

  const handleCancelTurn = async () => {
    if (activeSessionId && activeTurnId) {
      void chatFetch(
        `/officer/operations/manager/chat/sessions/${activeSessionId}/turns/${activeTurnId}/cancel`,
        { method: 'POST' },
      ).catch(() => undefined)
    }
    abortRef.current?.abort()
  }

  const resolvedDept = useMemo(
    () => departments.find((d) => d.department_id === resolvedDeptId) ?? null,
    [departments, resolvedDeptId],
  )

  const toolCallsByTurn = useMemo(() => {
    const map: Record<string, ChatToolCallRecord[]> = {}
    for (const tc of toolCalls) {
      const k = tc.turn_id ?? 'unscoped'
      if (!map[k]) map[k] = []
      map[k].push(tc)
    }
    return map
  }, [toolCalls])

  // Proposals & recovery items relevant specifically to THIS conversation.
  const previewProposals = useMemo(() => {
    const refSet = new Set(referencedProposalIds)
    return proposals.filter(
      (p) =>
        refSet.has(p.proposal_id) ||
        (resolvedDept && p.department_id === resolvedDept.department_id && (p.status === 'PENDING' || p.status === 'FAILED')),
    )
  }, [proposals, referencedProposalIds, resolvedDept])

  const recoveryProposals = useMemo(() => {
    const all: ChatRecoveryProposal[] = []
    for (const m of messages) {
      for (const rp of m.recovery_proposals ?? []) all.push(rp)
    }
    return all.slice(-5)
  }, [messages])

  const hasRelevantPreview = previewProposals.length > 0 || recoveryProposals.length > 0
  const showRightPanel = hasRelevantPreview && !previewDismissed

  // Deduplicate identical (proposal_id, version, hash) cards and mark only the highest
  // live pending version/hash actionable — older cards become historical/read-only immediately.
  const latestCardStateByPid = useMemo(() => {
    const maxSeen: Record<string, number> = {}
    for (const p of proposals) {
      maxSeen[p.proposal_id] = Math.max(maxSeen[p.proposal_id] ?? 0, p.proposal_version ?? 1)
    }
    for (const m of messages) {
      for (const blk of m.ui_blocks ?? []) {
        if (blk?.type === 'config_diff_card') {
          const pid = String(blk.proposal_id ?? '')
          const ver = Number(blk.proposal_version ?? 1)
          maxSeen[pid] = Math.max(maxSeen[pid] ?? 0, ver)
        }
      }
    }
    return maxSeen
  }, [messages, proposals])

  const liveProposalById = useMemo(() => {
    const map: Record<string, ChatProposalSummary> = {}
    for (const p of proposals) map[p.proposal_id] = p
    return map
  }, [proposals])

  const filterDisplayBlocks = (raw?: Array<Record<string, unknown>>) => {
    const seenKeys = new Set<string>()
    const out: Array<Record<string, unknown>> = []
    for (const blk of raw ?? []) {
      if (!blk || blk.type === 'tool_sources') continue
      if (blk.type === 'config_diff_card') {
        const pid = String(blk.proposal_id ?? '')
        const ver = Number(blk.proposal_version ?? 1)
        const sha = String(blk.content_sha256 ?? '')
        const dedupKey = `${pid}:${ver}:${sha}`
        if (seenKeys.has(dedupKey)) continue
        seenKeys.add(dedupKey)
        const live = liveProposalById[pid]
        const maxVer = latestCardStateByPid[pid] ?? ver
        const liveVer = live?.proposal_version ?? ver
        const liveSha = live?.content_sha256 ?? sha
        const liveStatus = live?.status ?? String(blk.status ?? 'PENDING')
        const isActionableLatest =
          !blk.historical_only &&
          blk.is_latest !== false &&
          ver === maxVer &&
          ver === liveVer &&
          sha === liveSha &&
          (liveStatus === 'PENDING' || liveStatus === 'FAILED')
        out.push({
          ...blk,
          status: ver === liveVer && sha === liveSha ? liveStatus : blk.status,
          is_latest: isActionableLatest,
          historical_only: !isActionableLatest,
          superseded_by_version: ver < maxVer ? maxVer : (blk.superseded_by_version ?? null),
        })
        continue
      }
      out.push(blk)
    }
    return out
  }

  return (
    <div
      data-testid="manager-architect-shell"
      className="flex h-[calc(100vh-196px)] min-h-[560px] overflow-hidden rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)]"
    >
      {/* Left collapsible chat history sidebar */}
      {historyOpen && (
        <aside
          aria-label="Conversation history"
          className="flex w-60 shrink-0 flex-col border-r border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]"
        >
          <div className="flex items-center justify-between gap-2 px-3 py-2.5">
            <button
              type="button"
              disabled={sending}
              onClick={() => void createNewSession()}
              className="flex h-8 flex-1 items-center gap-2 rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 text-xs font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-surface-subtle)]"
            >
              <PlusIcon />
              <span>New chat</span>
            </button>
          </div>

          <div className="flex-1 overflow-y-auto px-2 pb-2">
            {sessions.length === 0 ? (
              <p className="px-2 py-4 text-[11px] text-[var(--ls-muted)]">No saved chats yet.</p>
            ) : (
              <ul className="space-y-0.5">
                {sessions.map((s) => {
                  const active = s.session_id === activeSessionId
                  return (
                    <li key={s.session_id}>
                      <button
                        type="button"
                        onClick={() => void loadSessionDetail(s.session_id)}
                        className={`flex h-9 w-full items-center justify-between gap-2 rounded-md px-2.5 text-left text-xs transition-colors ${
                          active
                            ? 'bg-[var(--ls-surface)] font-medium text-[var(--ls-ink)] shadow-[0_0_0_1px_var(--ls-divider)]'
                            : 'text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface)]/70'
                        }`}
                      >
                        <span className="truncate">{s.title}</span>
                        <span className="shrink-0 font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
                          {s.message_count}
                        </span>
                      </button>
                    </li>
                  )
                })}
              </ul>
            )}
          </div>

          <div className="border-t border-[var(--ls-divider)] p-2">
            <button
              type="button"
              onClick={() => setToolsOpen((v) => !v)}
              className="flex h-8 w-full items-center justify-between rounded-md px-2.5 text-[11px] text-[var(--ls-muted)] transition-colors hover:bg-[var(--ls-surface)] hover:text-[var(--ls-ink)]"
            >
              <span>Registered tools</span>
              <span className="font-mono tabular-nums">{toolsMeta.length}</span>
            </button>
          </div>
        </aside>
      )}

      {/* Spacious central conversation */}
      <div className="flex min-w-0 flex-1 flex-col bg-[var(--ls-surface)]">
        {/* Minimal top bar */}
        <header className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-[var(--ls-divider)] px-4">
          <div className="flex min-w-0 items-center gap-2.5">
            <button
              type="button"
              aria-label={historyOpen ? 'Collapse chat history' : 'Expand chat history'}
              onClick={() => setHistoryOpen((v) => !v)}
              className="flex h-8 w-8 items-center justify-center rounded-md text-[var(--ls-ink-secondary)] transition-colors hover:bg-[var(--ls-surface-subtle)]"
            >
              <SidebarIcon />
            </button>
            <span className="text-sm font-medium text-[var(--ls-ink)]">Manager</span>
            <span className="font-mono text-[11px] text-[var(--ls-muted)]">{policyVersion}</span>
            {resolvedDept && (
              <span
                data-testid="active-context-chip"
                className="inline-flex items-center gap-1.5 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2.5 py-0.5 text-[11px] text-[var(--ls-ink-secondary)]"
              >
                <span className="font-mono font-medium text-[var(--ls-ink)]">
                  {resolvedDept.source_department_id}
                </span>
                <span className="max-w-[140px] truncate">{resolvedDept.department_name}</span>
                <button
                  type="button"
                  aria-label="Clear conversation context"
                  onClick={() => void updateSessionContext('')}
                  className="ml-0.5 text-[var(--ls-muted)] hover:text-[var(--ls-ink)]"
                >
                  ×
                </button>
              </span>
            )}
          </div>

          <div className="flex shrink-0 items-center gap-2">
            {hasRelevantPreview && !showRightPanel && (
              <Button variant="secondary" size="sm" onClick={() => setPreviewDismissed(false)}>
                Preview ({previewProposals.length + recoveryProposals.length})
              </Button>
            )}
            <button
              type="button"
              onClick={onSwitchToBatch}
              className="rounded-md px-2.5 py-1.5 text-xs text-[var(--ls-ink-secondary)] transition-colors hover:bg-[var(--ls-surface-subtle)] hover:text-[var(--ls-ink)]"
            >
              Batch admin
            </button>
          </div>
        </header>

        {toolsOpen && (
          <div className="max-h-56 shrink-0 overflow-y-auto border-b border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-6 py-3">
            <div className="mb-2 flex items-center justify-between text-[11px]">
              <span className="font-medium text-[var(--ls-ink)]">Registered tools ({toolsMeta.length})</span>
              <button
                type="button"
                onClick={() => setToolsOpen(false)}
                className="text-[var(--ls-muted)] hover:text-[var(--ls-ink)]"
              >
                Close
              </button>
            </div>
            <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2 lg:grid-cols-3">
              {toolsMeta.map((t) => (
                <div key={t.name} className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-[11px]">
                  <div className="flex items-center justify-between gap-2">
                    <code className="font-mono text-[10px] font-medium text-[var(--ls-ink)]">{t.name}</code>
                    <span className="text-[10px] text-[var(--ls-muted)]">
                      {t.mode === 'read_only' ? 'Read' : 'Proposal'}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Scrollable central thread */}
        <div className="flex-1 overflow-y-auto">
          <div className="mx-auto flex w-full max-w-3xl flex-col gap-6 px-6 py-6">
            {errorText && (
              <div role="alert" className="rounded-lg border border-red-200 bg-red-50/70 px-3.5 py-2.5 text-xs text-red-900">
                {errorText}
              </div>
            )}

            {loadingSession && (
              <p className="text-center text-xs text-[var(--ls-muted)]">Loading conversation...</p>
            )}

            {!loadingSession && messages.length === 0 && (
              <div className="flex min-h-[340px] flex-col items-center justify-center text-center">
                <h2 className="text-xl font-medium tracking-[-0.01em] text-[var(--ls-ink)]">
                  What would you like to manage?
                </h2>
                <p className="mt-1.5 max-w-md text-xs text-[var(--ls-muted)]">
                  Mention any department, policy category, or operational issue naturally. Proposals always require review before publishing.
                </p>
                <div className="mt-6 flex flex-wrap justify-center gap-2">
                  {[
                    'Inspect Water Supply live config and readiness',
                    'Summarize queue failures and channel readiness',
                    'Explain C038 effective policy in Biloli',
                  ].map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => void sendPrompt(prompt)}
                      className="rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3.5 py-1.5 text-xs text-[var(--ls-ink-secondary)] transition-colors hover:border-[var(--ls-ink-secondary)] hover:text-[var(--ls-ink)]"
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((m, idx) => {
              const isUser = m.role === 'user'
              const turnTools = !isUser ? toolCallsByTurn[m.turn_id] ?? [] : []
              const displayBlocks = !isUser ? filterDisplayBlocks(m.ui_blocks) : []
              const toolSummaryKey = `${m.turn_id}:${idx}`
              const toolsExpanded = Boolean(expandedToolSummaries[toolSummaryKey])
              const totalMs = turnTools.reduce((acc, tc) => acc + Number(tc.duration_ms ?? 0), 0)

              if (isUser) {
                return (
                  <div key={`${m.turn_id}-u-${idx}`} className="flex justify-end">
                    <div className="max-w-[78%] rounded-2xl bg-[var(--ls-surface-subtle)] px-4 py-2.5 text-sm leading-relaxed text-[var(--ls-ink)]">
                      {m.content}
                    </div>
                  </div>
                )
              }

              return (
                <article key={`${m.turn_id}-a-${idx}`} className="space-y-3 text-sm leading-relaxed text-[var(--ls-ink)]">
                  {turnTools.length > 0 && (
                    <div>
                      <button
                        type="button"
                        aria-expanded={toolsExpanded}
                        onClick={() =>
                          setExpandedToolSummaries((prev) => ({
                            ...prev,
                            [toolSummaryKey]: !prev[toolSummaryKey],
                          }))
                        }
                        className="inline-flex items-center gap-2 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2.5 py-1 text-[11px] text-[var(--ls-ink-secondary)] transition-colors hover:text-[var(--ls-ink)]"
                      >
                        <span className={`inline-block h-1.5 w-1.5 rounded-full ${outcomeDotClass(turnTools[turnTools.length - 1].outcome)}`} />
                        <span>
                          {turnTools.length} {turnTools.length === 1 ? 'tool' : 'tools'} · {turnTools.map((t) => t.tool_name).join(', ')}
                        </span>
                        <span className="font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
                          {totalMs}ms {toolsExpanded ? '▾' : '▸'}
                        </span>
                      </button>

                      {toolsExpanded && (
                        <div className="mt-2 space-y-1.5 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-2.5 text-[11px]">
                          {turnTools.map((tc, tIdx) => (
                            <div
                              key={`${m.turn_id}-tc-${tc.call_id ?? tIdx}`}
                              className="space-y-1 border-b border-[var(--ls-divider)] pb-1.5 font-mono text-[10px] last:border-b-0 last:pb-0"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <span className="font-medium text-[var(--ls-ink)]">{tc.tool_name}</span>
                                <span className="text-[var(--ls-muted)] tabular-nums">
                                  {tc.outcome} · {tc.duration_ms ?? 0}ms
                                </span>
                              </div>
                              <div className="text-[var(--ls-ink-secondary)]">
                                args: {JSON.stringify(tc.arguments ?? {})}
                              </div>
                              {tc.source_refs && tc.source_refs.length > 0 && (
                                <div className="text-[var(--ls-muted)]">
                                  sources: {tc.source_refs.join(', ')}
                                </div>
                              )}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}

                  {m.content && (
                    <div className="whitespace-pre-wrap text-[14px] leading-6 text-[var(--ls-ink)]">
                      {m.content}
                    </div>
                  )}

                  {displayBlocks.length > 0 && (
                    <ManagerUiBlocks
                      blocks={displayBlocks}
                      onOpenProposal={onOpenProposal}
                      onProposalsChanged={onProposalsChanged}
                      onInspectDepartment={(deptId) => void updateSessionContext(deptId)}
                    />
                  )}

                  {m.ambiguous_candidates && m.ambiguous_candidates.length > 0 && (
                    <div className="flex flex-wrap gap-1.5 pt-1">
                      {m.ambiguous_candidates.map((cand) => (
                        <button
                          key={cand.department_id}
                          type="button"
                          disabled={sending}
                          onClick={() => {
                            void updateSessionContext(cand.department_id)
                            void sendPrompt(
                              `${cand.source_department_id} (${cand.department_name})`,
                              cand.department_id,
                            )
                          }}
                          className="rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3 py-1 text-xs text-[var(--ls-ink)] transition-colors hover:border-[var(--ls-ink-secondary)]"
                        >
                          {cand.source_department_id} — {cand.department_name}
                        </button>
                      ))}
                    </div>
                  )}

                  {m.status === 'error' && lastFailedPrompt && idx === messages.length - 1 && (
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={sending}
                      onClick={() => void sendPrompt(lastFailedPrompt)}
                    >
                      Retry turn
                    </Button>
                  )}
                </article>
              )
            })}
            <div ref={scrollEndRef} />
          </div>
        </div>

        {/* Sticky bottom composer */}
        <div className="shrink-0 border-t border-[var(--ls-divider)] bg-[var(--ls-surface)] px-4 py-3">
          <form
            className="mx-auto w-full max-w-3xl"
            onSubmit={(e) => {
              e.preventDefault()
              void sendPrompt(draftInput)
            }}
          >
            <div className="flex items-end gap-2 rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3.5 py-2 focus-within:border-[var(--ls-ink-secondary)]">
              <textarea
                rows={1}
                value={draftInput}
                disabled={sending}
                onChange={(e) => setDraftInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    void sendPrompt(draftInput)
                  }
                }}
                placeholder="Ask Manager to inspect an employee, propose a change, check operations, or explain policy..."
                className="max-h-32 min-h-[28px] flex-1 resize-none bg-transparent py-1 text-sm text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)] focus:outline-none"
              />
              {sending ? (
                <Button type="button" variant="secondary" size="sm" onClick={() => void handleCancelTurn()}>
                  Stop
                </Button>
              ) : (
                <button
                  type="submit"
                  aria-label="Send message"
                  disabled={!draftInput.trim()}
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[var(--ls-ink)] text-[var(--ls-surface)] transition-opacity disabled:opacity-30"
                >
                  <SendIcon />
                </button>
              )}
            </div>
          </form>
        </div>
      </div>

      {/* Optional right-side preview panel — appears ONLY when relevant config/report exists */}
      {showRightPanel && (
        <aside
          aria-label="Preview panel"
          className="flex w-[360px] shrink-0 flex-col border-l border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]"
        >
          <div className="flex h-12 shrink-0 items-center justify-between border-b border-[var(--ls-divider)] px-4">
            <span className="text-xs font-medium text-[var(--ls-ink)]">Active previews</span>
            <button
              type="button"
              aria-label="Close preview panel"
              onClick={() => setPreviewDismissed(true)}
              className="text-sm text-[var(--ls-muted)] hover:text-[var(--ls-ink)]"
            >
              ×
            </button>
          </div>
          <div className="flex-1 space-y-3 overflow-y-auto p-3.5">
            {resolvedDept && (
              <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="font-medium text-[var(--ls-ink)]">
                      {resolvedDept.source_department_id} — {resolvedDept.department_name}
                    </div>
                    <div className="mt-0.5 text-[11px] text-[var(--ls-muted)]">
                      {resolvedDept.taluka_scope_count} talukas · {resolvedDept.local_rule_override_count} local rules
                    </div>
                  </div>
                  <StatusBadge
                    label={resolvedDept.previous_revision ? `Live v${resolvedDept.previous_revision}` : 'Draft'}
                    tone={resolvedDept.previous_revision ? 'success' : 'neutral'}
                  />
                </div>
                <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-[var(--ls-muted)]">
                  <span>KB: {resolvedDept.knowledge_memory?.knowledge_status ?? 'unconfigured'}</span>
                  <span>Gmail: {resolvedDept.communication_bindings?.gmail_mailbox_status ?? 'unconfigured'}</span>
                  <span>
                    WhatsApp: {resolvedDept.communication_bindings?.whatsapp_channel_status === 'enabled' ? 'enabled' : 'disabled'}
                  </span>
                </div>
              </div>
            )}

            {previewProposals.map((p) => (
              <div
                key={p.proposal_id}
                className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-[var(--ls-ink)]">
                    {p.source_department_id} · {p.action}
                  </span>
                  <StatusBadge
                    label={p.status === 'APPROVED' && p.published_revision ? `v${p.published_revision}` : p.status}
                    tone={p.status === 'APPROVED' ? 'success' : p.status === 'FAILED' ? 'danger' : 'warning'}
                  />
                </div>
                <div className="mt-1 font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
                  v{p.proposal_version ?? 1}
                  {p.content_sha256 ? ` · ${p.content_sha256.slice(0, 12)}` : ''}
                  {p.manual_edited ? ' · edited' : ''}
                </div>
                <div className="mt-2.5">
                  <Button variant="secondary" size="sm" onClick={() => onOpenProposal(p.proposal_id)}>
                    {p.status === 'PENDING' || p.status === 'FAILED' ? 'Review & Edit' : 'View'}
                  </Button>
                </div>
              </div>
            ))}

            {recoveryProposals.map((rp) => (
              <div
                key={rp.proposal_id}
                className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <code className="font-mono font-medium text-[var(--ls-ink)]">{rp.operation}</code>
                  <StatusBadge label="Needs approval" tone="warning" />
                </div>
                <p className="mt-1 text-[11px] text-[var(--ls-muted)]">{rp.reason}</p>
              </div>
            ))}
          </div>
        </aside>
      )}
    </div>
  )
}
