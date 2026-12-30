import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Button, InlineNotice, StatusBadge } from '../../components/ui'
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

export const ManagerChatWorkspace: React.FC<ManagerChatWorkspaceProps> = ({
  departments,
  proposals,
  policyVersion,
  onOpenProposal,
  onProposalsChanged,
}) => {
  const [sessions, setSessions] = useState<ChatSessionSummary[]>([])
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null)
  const [selectedDeptId, setSelectedDeptId] = useState<string>('')
  const [messages, setMessages] = useState<ChatMessageRecord[]>([])
  const [toolCalls, setToolCalls] = useState<ChatToolCallRecord[]>([])
  const [referencedProposalIds, setReferencedProposalIds] = useState<string[]>([])
  const [toolsMeta, setToolsMeta] = useState<ChatToolMeta[]>([])
  const [showToolsCatalog, setShowToolsCatalog] = useState(false)

  const [draftInput, setDraftInput] = useState('')
  const [sending, setSending] = useState(false)
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null)
  const [expandedToolKeys, setExpandedToolKeys] = useState<Record<string, boolean>>({})
  const [errorText, setErrorText] = useState<string | null>(null)
  const [loadingSession, setLoadingSession] = useState(false)
  const [lastFailedPrompt, setLastFailedPrompt] = useState<string | null>(null)

  const scrollEndRef = useRef<HTMLDivElement | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  const loadSessionDetail = useCallback(async (sessionId: string) => {
    setLoadingSession(true)
    setErrorText(null)
    try {
      const detail = await chatFetch<{
        session_id: string
        selected_department_id: string | null
        messages: ChatMessageRecord[]
        tool_calls: ChatToolCallRecord[]
        referenced_proposal_ids: string[]
      }>(`/officer/operations/manager/chat/sessions/${sessionId}`)
      setActiveSessionId(detail.session_id)
      setSelectedDeptId(detail.selected_department_id ?? '')
      setMessages(detail.messages ?? [])
      setToolCalls(detail.tool_calls ?? [])
      setReferencedProposalIds(detail.referenced_proposal_ids ?? [])
      try {
        window.sessionStorage.setItem(SESSION_STORAGE_KEY, detail.session_id)
      } catch {
        // ignore storage restrictions
      }
    } catch (err) {
      setErrorText(err instanceof Error ? err.message : 'Could not load chat session.')
    } finally {
      setLoadingSession(false)
    }
  }, [])

  const createNewSession = useCallback(
    async (deptId?: string) => {
      setErrorText(null)
      try {
        const created = await chatFetch<{
          session_id: string
          title: string
          selected_department_id: string | null
        }>('/officer/operations/manager/chat/sessions', {
          method: 'POST',
          body: JSON.stringify({
            title: deptId
              ? `${departments.find((d) => d.department_id === deptId)?.source_department_id ?? 'Scoped'} session`
              : 'Manager session',
            selected_department_id: deptId || null,
          }),
        })
        const listRes = await chatFetch<{ items: ChatSessionSummary[] }>(
          '/officer/operations/manager/chat/sessions',
        )
        setSessions(listRes.items ?? [])
        setActiveSessionId(created.session_id)
        setSelectedDeptId(created.selected_department_id ?? '')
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
    [departments],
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

  const handleSelectDepartment = async (nextDeptId: string) => {
    setSelectedDeptId(nextDeptId)
    if (!activeSessionId) return
    try {
      await chatFetch(`/officer/operations/manager/chat/sessions/${activeSessionId}/context`, {
        method: 'PATCH',
        body: JSON.stringify({ selected_department_id: nextDeptId || null }),
      })
    } catch (err) {
      setErrorText(err instanceof Error ? err.message : 'Could not update selected employee.')
    }
  }

  const sendPrompt = async (promptText: string, overrideDeptId?: string) => {
    const clean = promptText.trim()
    if (!clean || sending) return
    setErrorText(null)
    setLastFailedPrompt(null)

    let targetSessionId = activeSessionId
    if (!targetSessionId) {
      targetSessionId = await createNewSession(overrideDeptId ?? (selectedDeptId || undefined))
      if (!targetSessionId) return
    }

    const turnId = createTurnUuid()
    const deptForTurn = overrideDeptId !== undefined ? overrideDeptId : selectedDeptId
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
      if (res.tool_calls?.length) {
        setToolCalls((prev) => [...prev, ...res.tool_calls])
      }
      if (res.referenced_proposal_ids?.length) {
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
            content: 'Request cancelled.',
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

  const selectedDept = useMemo(
    () => departments.find((d) => d.department_id === selectedDeptId) ?? null,
    [departments, selectedDeptId],
  )

  const latestTurnTools = useMemo(() => {
    const lastAssistant = [...messages].reverse().find((m) => m.role === 'assistant')
    if (!lastAssistant) return toolCalls.slice(-6)
    return toolCalls.filter((tc) => tc.turn_id === lastAssistant.turn_id)
  }, [messages, toolCalls])

  const sideProposals = useMemo(() => {
    const refSet = new Set(referencedProposalIds)
    const prioritized = proposals.filter(
      (p) =>
        refSet.has(p.proposal_id) ||
        (selectedDept && p.department_id === selectedDept.department_id),
    )
    if (prioritized.length > 0) return prioritized.slice(0, 8)
    return proposals.filter((p) => p.status === 'PENDING' || p.status === 'FAILED').slice(0, 6)
  }, [proposals, referencedProposalIds, selectedDept])

  const recoveryProposals = useMemo(() => {
    const all: ChatRecoveryProposal[] = []
    for (const m of messages) {
      for (const rp of m.recovery_proposals ?? []) {
        all.push(rp)
      }
    }
    return all.slice(-5)
  }, [messages])

  const toggleToolExpand = (key: string) => {
    setExpandedToolKeys((prev) => ({ ...prev, [key]: !prev[key] }))
  }

  const toolCallsByTurn = useMemo(() => {
    const map: Record<string, ChatToolCallRecord[]> = {}
    for (const tc of toolCalls) {
      const k = tc.turn_id ?? 'unscoped'
      if (!map[k]) map[k] = []
      map[k].push(tc)
    }
    return map
  }, [toolCalls])

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-4 py-3">
        <div className="flex flex-wrap items-center gap-2">
          <label className="text-xs text-[var(--ls-muted)]" htmlFor="manager-session-select">
            Session
          </label>
          <select
            id="manager-session-select"
            value={activeSessionId ?? ''}
            onChange={(e) => {
              if (e.target.value) void loadSessionDetail(e.target.value)
            }}
            className="h-8 rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2 text-xs text-[var(--ls-ink)] focus:outline-none"
          >
            <option value="">No active session</option>
            {sessions.map((s) => (
              <option key={s.session_id} value={s.session_id}>
                {s.title} ({s.message_count})
              </option>
            ))}
          </select>
          <Button
            variant="secondary"
            size="sm"
            disabled={sending}
            onClick={() => void createNewSession(selectedDeptId || undefined)}
          >
            New chat
          </Button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label className="text-xs text-[var(--ls-muted)]" htmlFor="manager-employee-select">
            Selected employee
          </label>
          <select
            id="manager-employee-select"
            value={selectedDeptId}
            onChange={(e) => void handleSelectDepartment(e.target.value)}
            className="h-8 min-w-[220px] rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2 text-xs text-[var(--ls-ink)] focus:outline-none"
          >
            <option value="">All departments (no selection)</option>
            {departments.map((d) => (
              <option key={d.department_id} value={d.department_id}>
                {d.source_department_id} — {d.department_name}
              </option>
            ))}
          </select>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setShowToolsCatalog((v) => !v)}
          >
            {showToolsCatalog ? 'Hide tools' : `Tools (${toolsMeta.length})`}
          </Button>
        </div>
      </div>

      {showToolsCatalog && (
        <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
          <div className="mb-2 flex items-center justify-between">
            <h3 className="text-xs font-semibold text-[var(--ls-ink)]">Registered Manager tools</h3>
            <span className="text-[11px] text-[var(--ls-muted)]">
              Read-only tools run immediately · proposal tools require version/hash-fenced approval
            </span>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {toolsMeta.map((t) => (
              <div
                key={t.name}
                className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-2.5 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <code className="font-mono text-[11px] font-medium text-[var(--ls-ink)]">{t.name}</code>
                  <span className="text-[10px] text-[var(--ls-muted)]">
                    {t.mode === 'read_only' ? 'Read' : 'Proposal'}
                  </span>
                </div>
                <p className="mt-1 text-[11px] text-[var(--ls-muted)]">{t.description}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {errorText && <InlineNotice tone="danger" description={errorText} />}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_360px]">
        <section
          aria-label="Manager Agent conversation"
          className="flex min-h-[560px] flex-col rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)]"
        >
          <div className="flex items-center justify-between border-b border-[var(--ls-divider)] px-4 py-3">
            <div>
              <h3 className="text-sm font-medium text-[var(--ls-ink)]">Manager workspace</h3>
              <p className="text-[11px] text-[var(--ls-muted)]">
                Active policy <span className="font-mono">{policyVersion}</span>
                {selectedDept ? ` · Scoped to ${selectedDept.source_department_id}` : ' · No employee pinned'}
              </p>
            </div>
            <span className="font-mono text-[11px] text-[var(--ls-muted)] tabular-nums">
              {messages.length} msg
            </span>
          </div>

          <div className="flex-1 space-y-4 overflow-y-auto p-4">
            {loadingSession && (
              <p className="text-xs text-[var(--ls-muted)]">Loading persisted session...</p>
            )}
            {!loadingSession && messages.length === 0 && (
              <div className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-4 text-xs text-[var(--ls-ink-secondary)]">
                <p className="font-medium text-[var(--ls-ink)]">Ask Manager Agent to inspect, diagnose, or draft a scoped proposal</p>
                <p className="mt-1 text-[11px] text-[var(--ls-muted)]">
                  Consequential changes never publish or activate automatically. Every proposal opens in the 5-tab Review &amp; Edit drawer.
                </p>
                <div className="mt-3 flex flex-wrap gap-2">
                  {[
                    'Inspect D002 live config and readiness',
                    'Summarize queue failures and channel readiness',
                    'Explain C038 effective policy in Biloli and missing-taluka rules',
                  ].map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => void sendPrompt(prompt)}
                      className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-left text-[11px] text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-surface-subtle)]"
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((m, idx) => {
              const turnTools = m.role === 'assistant' ? toolCallsByTurn[m.turn_id] ?? [] : []
              const isUser = m.role === 'user'
              return (
                <div
                  key={`${m.turn_id}-${m.role}-${idx}`}
                  className={isUser ? 'flex justify-end' : 'flex justify-start'}
                >
                  <div
                    className={
                      isUser
                        ? 'max-w-[82%] rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3.5 py-2.5 text-xs text-[var(--ls-ink)]'
                        : 'w-full max-w-[92%] space-y-2 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-4 py-3 text-xs text-[var(--ls-ink)]'
                    }
                  >
                    {!isUser && (
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--ls-muted)]">
                        <span className="font-medium text-[var(--ls-ink-secondary)]">Manager</span>
                        <span className="font-mono text-[10px]">
                          {m.status && m.status !== 'completed' ? `${m.status} · ` : ''}
                          {m.model_method ?? 'runtime'}
                        </span>
                      </div>
                    )}

                    <div className="whitespace-pre-wrap leading-relaxed">{m.content}</div>

                    {!isUser && m.ui_blocks && m.ui_blocks.length > 0 && (
                      <ManagerUiBlocks
                        blocks={m.ui_blocks}
                        onOpenProposal={onOpenProposal}
                        onProposalsChanged={onProposalsChanged}
                        onInspectDepartment={(deptId) => void handleSelectDepartment(deptId)}
                      />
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

                    {m.ambiguous_candidates && m.ambiguous_candidates.length > 0 && (
                      <div className="pt-1">
                        <div className="mb-1.5 text-[11px] text-[var(--ls-muted)]">Select the intended department:</div>
                        <div className="flex flex-wrap gap-1.5">
                          {m.ambiguous_candidates.map((cand) => (
                            <button
                              key={cand.department_id}
                              type="button"
                              disabled={sending}
                              onClick={() => {
                                void handleSelectDepartment(cand.department_id)
                                void sendPrompt(
                                  `Use ${cand.source_department_id} (${cand.department_name}).`,
                                  cand.department_id,
                                )
                              }}
                              className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)] transition-colors hover:border-[var(--ls-ink-secondary)]"
                            >
                              {cand.source_department_id} — {cand.department_name}
                            </button>
                          ))}
                        </div>
                      </div>
                    )}

                    {turnTools.length > 0 && (
                      <div className="space-y-1.5 border-t border-[var(--ls-divider)] pt-2">
                        {turnTools.map((tc, tIdx) => {
                          const tKey = `${m.turn_id}:${tc.call_id ?? tIdx}`
                          const expanded = Boolean(expandedToolKeys[tKey])
                          return (
                            <div
                              key={tKey}
                              className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] text-[11px]"
                            >
                              <button
                                type="button"
                                onClick={() => toggleToolExpand(tKey)}
                                className="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left"
                              >
                                <span className="flex items-center gap-2">
                                  <span className={`inline-block h-1.5 w-1.5 rounded-full ${outcomeDotClass(tc.outcome)}`} />
                                  <code className="font-mono font-medium text-[var(--ls-ink)]">{tc.tool_name}</code>
                                </span>
                                <span className="font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
                                  {tc.outcome} · {tc.duration_ms ?? 0}ms {expanded ? '−' : '+'}
                                </span>
                              </button>
                              {expanded && (
                                <div className="space-y-1.5 border-t border-[var(--ls-divider)] px-2.5 py-2 font-mono text-[10px] text-[var(--ls-ink-secondary)]">
                                  <div>args: {JSON.stringify(tc.arguments ?? {})}</div>
                                  {tc.source_refs && tc.source_refs.length > 0 && (
                                    <div>sources: {tc.source_refs.join(', ')}</div>
                                  )}
                                  {tc.result_preview && (
                                    <pre className="max-h-40 overflow-auto whitespace-pre-wrap text-[10px] text-[var(--ls-muted)]">
                                      {JSON.stringify(tc.result_preview, null, 2)}
                                    </pre>
                                  )}
                                </div>
                              )}
                            </div>
                          )
                        })}
                      </div>
                    )}

                    {m.referenced_proposal_ids && m.referenced_proposal_ids.length > 0 && (
                      <div className="flex flex-wrap gap-1.5 pt-1">
                        {m.referenced_proposal_ids.map((pid) => (
                          <Button
                            key={pid}
                            variant="secondary"
                            size="sm"
                            onClick={() => onOpenProposal(pid)}
                          >
                            Review proposal {pid.slice(0, 8)}
                          </Button>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              )
            })}
            <div ref={scrollEndRef} />
          </div>

          <form
            className="border-t border-[var(--ls-divider)] p-3"
            onSubmit={(e) => {
              e.preventDefault()
              void sendPrompt(draftInput)
            }}
          >
            <textarea
              rows={2}
              value={draftInput}
              disabled={sending}
              onChange={(e) => setDraftInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault()
                  void sendPrompt(draftInput)
                }
              }}
              placeholder="Ask to inspect an employee, propose a single-department edit, diagnose failures, or explain V4 policy"
              className="w-full resize-none rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3 py-2 text-xs text-[var(--ls-ink)] focus:outline-none"
            />
            <div className="mt-2 flex items-center justify-between gap-2">
              <span className="text-[11px] text-[var(--ls-muted)]">
                Bounded to 4 rounds / 8 tool calls per turn. No auto-publish or auto-activation.
              </span>
              <div className="flex items-center gap-2">
                {sending && (
                  <Button type="button" variant="secondary" size="sm" onClick={() => void handleCancelTurn()}>
                    Stop
                  </Button>
                )}
                <Button type="submit" variant="primary" size="sm" disabled={sending || !draftInput.trim()}>
                  {sending ? 'Running...' : 'Send'}
                </Button>
              </div>
            </div>
          </form>
        </section>

        <aside aria-label="Manager context panel" className="space-y-4">
          <section className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
            <h3 className="text-xs font-semibold text-[var(--ls-ink)]">Selected employee</h3>
            {!selectedDept ? (
              <p className="mt-2 text-[11px] text-[var(--ls-muted)]">
                No employee pinned. Choose a department above or ask Manager to inspect one.
              </p>
            ) : (
              <div className="mt-2 space-y-2 text-xs">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="font-medium text-[var(--ls-ink)]">
                      {selectedDept.source_department_id} — {selectedDept.department_name}
                    </div>
                    <div className="text-[11px] text-[var(--ls-muted)]">
                      {selectedDept.base_category_ids.length} base · {selectedDept.local_rule_override_count} local rules · {selectedDept.taluka_scope_count} talukas
                    </div>
                  </div>
                  <StatusBadge
                    label={selectedDept.previous_revision ? `Live v${selectedDept.previous_revision}` : 'Draft only'}
                    tone={selectedDept.previous_revision ? 'success' : 'neutral'}
                  />
                </div>
                <div className="grid grid-cols-2 gap-1.5 text-[11px]">
                  <div className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2 py-1">
                    <div className="text-[10px] text-[var(--ls-muted)]">Knowledge</div>
                    <div className="text-[var(--ls-ink)]">{selectedDept.knowledge_memory?.knowledge_status ?? 'unconfigured'}</div>
                  </div>
                  <div className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2 py-1">
                    <div className="text-[10px] text-[var(--ls-muted)]">Contacts</div>
                    <div className="text-[var(--ls-ink)] tabular-nums">
                      {selectedDept.communication_bindings?.field_contacts_count ?? 0} active
                    </div>
                  </div>
                  <div className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2 py-1">
                    <div className="text-[10px] text-[var(--ls-muted)]">Gmail</div>
                    <div className="text-[var(--ls-ink)]">{selectedDept.communication_bindings?.gmail_mailbox_status ?? 'unconfigured'}</div>
                  </div>
                  <div className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2 py-1">
                    <div className="text-[10px] text-[var(--ls-muted)]">WhatsApp</div>
                    <div className="text-[var(--ls-ink)]">
                      {selectedDept.communication_bindings?.whatsapp_channel_status === 'enabled' ? 'enabled' : 'disabled'}
                    </div>
                  </div>
                </div>
              </div>
            )}
          </section>

          <section className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
            <h3 className="text-xs font-semibold text-[var(--ls-ink)]">Live tool results</h3>
            {latestTurnTools.length === 0 ? (
              <p className="mt-2 text-[11px] text-[var(--ls-muted)]">No tools invoked in this session yet.</p>
            ) : (
              <ul className="mt-2 space-y-1.5 text-[11px]">
                {latestTurnTools.map((tc, i) => (
                  <li
                    key={`${tc.call_id ?? i}-side`}
                    className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2.5 py-1.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="flex items-center gap-1.5">
                        <span className={`inline-block h-1.5 w-1.5 rounded-full ${outcomeDotClass(tc.outcome)}`} />
                        <code className="font-mono text-[10px] text-[var(--ls-ink)]">{tc.tool_name}</code>
                      </span>
                      <span className="font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">{tc.outcome}</span>
                    </div>
                    {tc.source_refs && tc.source_refs.length > 0 && (
                      <div className="mt-0.5 truncate font-mono text-[10px] text-[var(--ls-muted)]">
                        {tc.source_refs.join(', ')}
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
            <h3 className="text-xs font-semibold text-[var(--ls-ink)]">Proposed changes &amp; approvals</h3>
            {sideProposals.length === 0 && recoveryProposals.length === 0 ? (
              <p className="mt-2 text-[11px] text-[var(--ls-muted)]">
                No proposals queued for this context.
              </p>
            ) : (
              <div className="mt-2 space-y-2">
                {sideProposals.map((p) => (
                  <div
                    key={p.proposal_id}
                    className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-2.5 text-[11px]"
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
                    <div className="mt-1 font-mono text-[10px] text-[var(--ls-muted)]">
                      v{p.proposal_version ?? 1}
                      {p.content_sha256 ? ` · ${p.content_sha256.slice(0, 10)}` : ''}
                      {p.manual_edited ? ' · edited' : ''}
                    </div>
                    <div className="mt-2">
                      <Button variant="secondary" size="sm" onClick={() => onOpenProposal(p.proposal_id)}>
                        {p.status === 'PENDING' || p.status === 'FAILED' ? 'Review & Edit' : 'View'}
                      </Button>
                    </div>
                  </div>
                ))}

                {recoveryProposals.map((rp) => (
                  <div
                    key={rp.proposal_id}
                    className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-2.5 text-[11px]"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-medium text-[var(--ls-ink)]">{rp.operation}</span>
                      <StatusBadge label="Needs approval" tone="warning" />
                    </div>
                    <p className="mt-1 text-[var(--ls-muted)]">{rp.reason}</p>
                    <div className="mt-1 font-mono text-[10px] text-[var(--ls-muted)]">Not executed automatically</div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </aside>
      </div>
    </div>
  )
}
