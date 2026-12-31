import React, { useMemo, useState } from 'react'
import { ArrowRight } from 'lucide-react'
import { StatusBadge } from '../../../components/ui'
import { navigateSpa } from '../../ai-support/tourEngine'
import { SafeMarkdownText } from './SafeMarkdownText'
import type { StationDetailResponse } from './liveOfficeApi'
import { formatStatusTone } from './officeLayout'

export type InspectorTab = 'live' | 'decisions' | 'queue' | 'history'

interface WorkstationInspectorProps {
  selectedStationLabel?: string
  detail: StationDetailResponse | null
  loading: boolean
  error: string | null
  activeTab: InspectorTab
  onTabChange: (tab: InspectorTab) => void
  onSelectCase: (caseId: string) => void
  onLoadMoreHistory?: () => void
  onRetry?: () => void
}

const TABS: Array<{ id: InspectorTab; label: string }> = [
  { id: 'live', label: 'Live' },
  { id: 'decisions', label: 'Decisions' },
  { id: 'queue', label: 'Queue' },
  { id: 'history', label: 'History' },
]

function formatMetadataEntries(meta: Record<string, unknown>): Array<{ k: string; v: string }> {
  const out: Array<{ k: string; v: string }> = []
  for (const [key, val] of Object.entries(meta)) {
    if (val === null || val === undefined || val === '') continue
    const label = key.replace(/_/g, ' ')
    const text =
      typeof val === 'boolean' ? (val ? 'yes' : 'no') : String(val).slice(0, 80)
    out.push({ k: label, v: text })
  }
  return out
}

export const WorkstationInspector: React.FC<WorkstationInspectorProps> = ({
  selectedStationLabel,
  detail,
  loading,
  error,
  activeTab,
  onTabChange,
  onSelectCase,
  onLoadMoreHistory,
  onRetry,
}) => {
  const [expandedId, setExpandedId] = useState<string | null>(null)
  const [expandedDecisionId, setExpandedDecisionId] = useState<string | null>(null)
  const [query, setQuery] = useState('')

  const qNorm = query.trim().toLowerCase()

  const filteredLive = useMemo(() => {
    const items = detail?.live ?? []
    if (!qNorm) return items
    return items.filter(
      (i) =>
        i.title.toLowerCase().includes(qNorm) ||
        (i.tracking_ref ?? '').toLowerCase().includes(qNorm) ||
        i.status.toLowerCase().includes(qNorm) ||
        JSON.stringify(i.metadata).toLowerCase().includes(qNorm),
    )
  }, [detail, qNorm])

  const filteredDecisions = useMemo(() => {
    const items = detail?.decisions ?? []
    if (!qNorm) return items
    return items.filter(
      (d) =>
        d.explanation.toLowerCase().includes(qNorm) ||
        (d.tracking_ref ?? '').toLowerCase().includes(qNorm) ||
        (d.policy_result ?? '').toLowerCase().includes(qNorm),
    )
  }, [detail, qNorm])

  const filteredQueue = useMemo(() => {
    const items = detail?.queue ?? []
    if (!qNorm) return items
    return items.filter(
      (q) =>
        q.title.toLowerCase().includes(qNorm) ||
        (q.tracking_ref ?? '').toLowerCase().includes(qNorm) ||
        q.status.toLowerCase().includes(qNorm) ||
        (q.blocker ?? '').toLowerCase().includes(qNorm),
    )
  }, [detail, qNorm])

  const activeQueueItems = useMemo(
    () => filteredQueue.filter((q) => !q.is_archived),
    [filteredQueue],
  )
  const archivedQueueItems = useMemo(
    () => filteredQueue.filter((q) => q.is_archived),
    [filteredQueue],
  )

  const filteredHistory = useMemo(() => {
    const items = detail?.history ?? []
    if (!qNorm) return items
    return items.filter(
      (h) =>
        h.action.toLowerCase().includes(qNorm) ||
        h.summary.toLowerCase().includes(qNorm) ||
        (h.tracking_ref ?? '').toLowerCase().includes(qNorm) ||
        (h.tool_name ?? '').toLowerCase().includes(qNorm),
    )
  }, [detail, qNorm])

  const headerTitle = detail?.label ?? selectedStationLabel ?? 'Workstation Inspector'

  return (
    <aside
      aria-label="Workstation inspector"
      className="flex h-full min-h-0 flex-col overflow-hidden rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)]"
    >
      <div className="space-y-2 border-b border-[var(--ls-divider)] px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <h2 className="truncate text-sm font-semibold text-[var(--ls-ink)]">
              {headerTitle}
            </h2>
            {detail ? (
              <p className="font-mono text-[11px] text-[var(--ls-muted)]">
                {detail.department_code} · Read-only projection
              </p>
            ) : loading ? (
              <p className="font-mono text-[11px] text-[var(--ls-muted)]">Loading station…</p>
            ) : null}
          </div>
          {detail ? (
            <StatusBadge
              label={detail.availability.replace('_', ' ')}
              tone={formatStatusTone(detail.availability)}
            />
          ) : null}
        </div>

        {/* Registered capability adapters (hide redundant unlabeled badge matching header status) */}
        {detail && detail.capabilities.some((c) => c.provider || c.availability !== detail.availability) ? (
          <div className="flex flex-wrap gap-1.5">
            {detail.capabilities.map((cap) => (
              <span
                key={cap.capability_id}
                title={cap.reason ?? `${cap.label} v${cap.contract_version}`}
                className={`rounded border px-2 py-0.5 font-mono text-[10px] ${
                  cap.availability === 'ready'
                    ? 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
                    : 'border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)]'
                }`}
              >
                {cap.provider
                  ? `${cap.provider}: `
                  : `${cap.capability_id.split('.')[0]}: `}
                {cap.availability.replace('_', ' ')}
              </span>
            ))}
          </div>
        ) : null}

        <div role="tablist" aria-label="Inspector tabs" className="flex flex-wrap gap-1 pt-0.5">
          {TABS.map((tab) => {
            const active = activeTab === tab.id
            const count =
              tab.id === 'live'
                ? detail?.live.length ?? 0
                : tab.id === 'decisions'
                  ? detail?.decisions.length ?? 0
                  : tab.id === 'queue'
                    ? detail?.queue.filter((q) => !q.is_archived).length ?? 0
                    : detail?.history.length ?? 0
            return (
              <button
                key={tab.id}
                role="tab"
                type="button"
                aria-selected={active}
                onClick={() => onTabChange(tab.id)}
                className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                  active
                    ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                    : 'text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)]'
                }`}
              >
                {tab.label}
                {detail ? <span className="ml-1 opacity-75 tabular-nums">{count}</span> : null}
              </button>
            )
          })}
        </div>

        {detail ? (
          <input
            type="search"
            aria-label="Filter workstation records"
            placeholder="Filter records, refs, or tools…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]"
          />
        ) : null}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-4 text-xs">
        {loading && !detail ? (
          <div role="status" className="space-y-2 py-4 text-[var(--ls-muted)]">
            <p>Loading {selectedStationLabel ?? 'workstation'} records…</p>
            <div className="h-3 w-2/3 rounded bg-[var(--ls-surface-subtle)]" />
            <div className="h-3 w-1/2 rounded bg-[var(--ls-surface-subtle)]" />
          </div>
        ) : error ? (
          <div className="space-y-2 rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3 text-[var(--ls-state-danger-fg)]">
            <p>{error}</p>
            {onRetry ? (
              <button
                type="button"
                onClick={onRetry}
                className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-state-danger-fg)]"
              >
                Retry
              </button>
            ) : null}
          </div>
        ) : !detail ? (
          <p className="text-[var(--ls-muted)]">Select a workstation on the floor plan.</p>
        ) : (
          <div className="space-y-3">
            {activeTab === 'live' ? (
              filteredLive.length === 0 ? (
                <p className="text-[var(--ls-muted)]">
                  No active records at {detail.label} for {detail.department_code}
                  {qNorm ? ' matching filter.' : '.'}
                </p>
              ) : (
                <ul className="divide-y divide-[var(--ls-divider)]">
                  {filteredLive.map((item) => {
                    const metaEntries = formatMetadataEntries(item.metadata)
                    return (
                      <li key={item.item_id} className="space-y-1.5 py-2.5">
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <span className="font-medium text-[var(--ls-ink)]">{item.title}</span>
                          <StatusBadge
                            label={item.status}
                            tone={formatStatusTone(item.status)}
                          />
                        </div>
                        <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] text-[var(--ls-muted)]">
                          <span>{item.activity_label}</span>
                          {item.tracking_ref ? (
                            <button
                              type="button"
                              onClick={() => item.case_id && onSelectCase(item.case_id)}
                              className="text-[var(--ls-brand)] underline underline-offset-2"
                            >
                              {item.tracking_ref}
                            </button>
                          ) : null}
                          {item.epoch !== null ? <span>epoch {item.epoch}</span> : null}
                          {item.updated_at ? (
                            <span>{new Date(item.updated_at).toLocaleString()}</span>
                          ) : null}
                        </div>
                        {metaEntries.length > 0 ? (
                          <div className="flex flex-wrap gap-1.5 pt-0.5">
                            {metaEntries.map((m) => (
                              <span
                                key={m.k}
                                className="rounded bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--ls-ink-secondary)]"
                              >
                                <span className="text-[var(--ls-muted)]">{m.k}:</span> {m.v}
                              </span>
                            ))}
                          </div>
                        ) : null}
                        {item.blocker ? (
                          <p className="text-[11px] text-[var(--ls-state-danger-fg)]">Blocker: {item.blocker}</p>
                        ) : null}
                        {item.link_path ? (
                          <button
                            type="button"
                            onClick={() => navigateSpa(item.link_path!)}
                            className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--ls-link)] hover:underline"
                          >
                            Open authorized detail
                            <ArrowRight className="h-3 w-3 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                          </button>
                        ) : null}
                      </li>
                    )
                  })}
                </ul>
              )
            ) : null}

            {/* Provider-neutral communication cards on the Comms PC */}
            {activeTab === 'live' && detail.communications.length > 0 ? (
              <div className="space-y-2 border-t border-[var(--ls-divider)] pt-3">
                <div className="text-[11px] font-semibold text-[var(--ls-ink)]">
                  Provider-neutral communications ({detail.communications.length})
                </div>
                <ul className="space-y-2">
                  {detail.communications.map((cm) => (
                    <li
                      key={cm.record_id}
                      className="space-y-1 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-2.5"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-mono text-[10px] font-semibold text-[var(--ls-ink)]">
                          {cm.channel} / {cm.provider} · {cm.direction}
                        </span>
                        <StatusBadge label={cm.status} tone={formatStatusTone(cm.status)} />
                      </div>
                      {cm.subject ? (
                        <p className="font-medium text-[var(--ls-ink)]">{cm.subject}</p>
                      ) : null}
                      <div className="flex flex-wrap gap-2 font-mono text-[10px] text-[var(--ls-muted)]">
                        {cm.tracking_ref ? (
                          <button
                            type="button"
                            onClick={() => cm.case_id && onSelectCase(cm.case_id)}
                            className="text-[var(--ls-brand)] underline underline-offset-2"
                          >
                            {cm.tracking_ref}
                          </button>
                        ) : null}
                        {cm.recipient_masked ? <span>{cm.recipient_masked}</span> : null}
                        {cm.epoch !== null ? <span>e{cm.epoch}</span> : null}
                        {cm.attachment_refs.length > 0 ? (
                          <span>{cm.attachment_refs.length} attachment(s)</span>
                        ) : null}
                      </div>
                      {cm.interpretation_summary ? (
                        <p className="text-[11px] text-[var(--ls-ink-secondary)]">
                          {cm.interpretation_summary}
                        </p>
                      ) : null}
                      {cm.blocker ? (
                        <p className="text-[11px] text-[var(--ls-state-danger-fg)]">Blocker: {cm.blocker}</p>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            {activeTab === 'decisions' ? (
              filteredDecisions.length === 0 ? (
                <p className="text-[var(--ls-muted)]">
                  No recorded decisions or policy evaluations yet for this workstation.
                </p>
              ) : (
                <ul className="divide-y divide-[var(--ls-divider)]">
                  {filteredDecisions.map((d) => {
                    const isExpanded = expandedDecisionId === d.decision_id
                    const isLong = d.explanation.length > 260
                    const previewText =
                      isLong && !isExpanded
                        ? d.explanation.slice(0, 260).trimEnd() + '…'
                        : d.explanation
                    return (
                      <li key={d.decision_id} className="space-y-1.5 py-2.5">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-mono text-[10px] text-[var(--ls-muted)]">
                            {d.tracking_ref ? (
                              <button
                                type="button"
                                onClick={() => d.case_id && onSelectCase(d.case_id)}
                                className="text-[var(--ls-brand)] underline underline-offset-2"
                              >
                                {d.tracking_ref}
                              </button>
                            ) : (
                              d.source_table
                            )}
                          </span>
                          {d.policy_result ? (
                            <StatusBadge
                              label={d.policy_result}
                              tone={formatStatusTone(d.policy_result)}
                            />
                          ) : null}
                        </div>
                        {d.is_markdown ? (
                          <div className="rounded border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-2.5">
                            <SafeMarkdownText text={previewText} />
                          </div>
                        ) : (
                          <p className="leading-relaxed text-[var(--ls-ink)]">{previewText}</p>
                        )}
                        {isLong ? (
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedDecisionId(isExpanded ? null : d.decision_id)
                            }
                            className="text-[11px] font-medium text-[var(--ls-brand)] hover:underline"
                          >
                            {isExpanded ? 'Collapse details' : 'Expand full briefing'}
                          </button>
                        ) : null}
                        {d.uncertainty ? (
                          <p className="text-[11px] text-[var(--ls-state-warning-fg)]">Uncertainty: {d.uncertainty}</p>
                        ) : null}
                        {d.recommended_next_action ? (
                          <p className="text-[11px] text-[var(--ls-ink-secondary)]">
                            Next: {d.recommended_next_action}
                          </p>
                        ) : null}
                        {d.source_refs.length > 0 ? (
                          <p className="font-mono text-[10px] text-[var(--ls-muted)]">
                            Sources: {d.source_refs.join(', ')}
                          </p>
                        ) : null}
                        {d.link_path ? (
                          <button
                            type="button"
                            onClick={() => navigateSpa(d.link_path!)}
                            className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--ls-link)] hover:underline"
                          >
                            Open in Execution Explorer
                            <ArrowRight className="h-3 w-3 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                          </button>
                        ) : null}
                      </li>
                    )
                  })}
                </ul>
              )
            ) : null}

            {activeTab === 'queue' ? (
              filteredQueue.length === 0 ? (
                <p className="text-[var(--ls-muted)]">
                  No open jobs, armed waits, or archived failures at {detail.label}.
                </p>
              ) : (
                <div className="space-y-4">
                  <div className="space-y-1">
                    <div className="text-[11px] font-semibold text-[var(--ls-ink)]">
                      Active / open workload & armed waits ({activeQueueItems.length})
                    </div>
                    {activeQueueItems.length === 0 ? (
                      <p className="text-[var(--ls-muted)]">
                        No open jobs or armed waits right now.
                      </p>
                    ) : (
                      <ul className="divide-y divide-[var(--ls-divider)]">
                        {activeQueueItems.map((q) => (
                          <li key={q.item_id} className="space-y-1 py-2.5">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span className="font-medium text-[var(--ls-ink)]">{q.title}</span>
                              <StatusBadge label={q.status} tone={formatStatusTone(q.status)} />
                            </div>
                            <div className="flex flex-wrap gap-2 font-mono text-[10px] text-[var(--ls-muted)]">
                              <span>{q.kind}</span>
                              {q.tracking_ref ? (
                                <button
                                  type="button"
                                  onClick={() => q.case_id && onSelectCase(q.case_id)}
                                  className="text-[var(--ls-brand)] underline underline-offset-2"
                                >
                                  {q.tracking_ref}
                                </button>
                              ) : null}
                              {q.priority ? <span>{q.priority}</span> : null}
                              {q.attempt_count > 0 ? <span>attempt {q.attempt_count}</span> : null}
                            </div>
                            {q.dependency ? (
                              <p className="text-[11px] text-[var(--ls-ink-secondary)]">
                                Waiting for: {q.dependency}
                              </p>
                            ) : null}
                            {q.next_wake_at && q.status !== 'DEAD_LETTER' ? (
                              <p className="font-mono text-[10px] text-[var(--ls-muted)]">
                                Next wake: {new Date(q.next_wake_at).toLocaleString()}
                              </p>
                            ) : null}
                            {q.blocker ? (
                              <p className="text-[11px] text-[var(--ls-state-danger-fg)]">Blocker: {q.blocker}</p>
                            ) : null}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>

                  {archivedQueueItems.length > 0 ? (
                    <div className="space-y-1 border-t border-[var(--ls-divider)] pt-3">
                      <div className="text-[11px] font-semibold text-[var(--ls-ink-secondary)]">
                        Archived closed-case terminal failures ({archivedQueueItems.length})
                      </div>
                      <p className="text-[10.5px] text-[var(--ls-muted)]">
                        Historical records belonging to closed/rejected grievances — excluded from
                        active queue counts and never scheduled to wake.
                      </p>
                      <ul className="divide-y divide-[var(--ls-divider)] opacity-80">
                        {archivedQueueItems.map((q) => (
                          <li key={q.item_id} className="space-y-1 py-2">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span className="font-medium text-[var(--ls-ink-secondary)]">{q.title}</span>
                              <StatusBadge
                                label={`${q.status} (${q.canonical_status ?? 'CLOSED'})`}
                                tone="neutral"
                              />
                            </div>
                            <div className="flex flex-wrap gap-2 font-mono text-[10px] text-[var(--ls-muted)]">
                              {q.tracking_ref ? (
                                <button
                                  type="button"
                                  onClick={() => q.case_id && onSelectCase(q.case_id)}
                                  className="text-[var(--ls-brand)] underline underline-offset-2"
                                >
                                  {q.tracking_ref}
                                </button>
                              ) : null}
                              {q.attempt_count > 0 ? <span>attempt {q.attempt_count}</span> : null}
                            </div>
                            {q.blocker ? (
                              <p className="text-[11px] text-[var(--ls-ink-secondary)]">Reason: {q.blocker}</p>
                            ) : null}
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                </div>
              )
            ) : null}

            {activeTab === 'history' ? (
              filteredHistory.length === 0 ? (
                <p className="text-[var(--ls-muted)]">No historical records yet.</p>
              ) : (
                <div className="space-y-2">
                  <ul className="divide-y divide-[var(--ls-divider)]">
                    {filteredHistory.map((h) => {
                      const expanded = expandedId === h.event_id
                      return (
                        <li key={h.event_id} className="space-y-1 py-2.5">
                          <button
                            type="button"
                            onClick={() => setExpandedId(expanded ? null : h.event_id)}
                            className="flex w-full items-start justify-between gap-2 text-left"
                          >
                            <span className="flex flex-wrap items-center gap-1.5 font-mono text-[11px] font-medium text-[var(--ls-ink)]">
                              {h.is_tool_receipt ? (
                                <span className="rounded bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 text-[9px] font-semibold text-[var(--ls-brand)]">
                                  tool
                                </span>
                              ) : null}
                              <span>{h.tool_name ?? h.action}</span>
                            </span>
                            <span className="shrink-0 font-mono text-[10px] text-[var(--ls-muted)]">
                              {h.duration_ms !== null ? `${h.duration_ms}ms · ` : ''}
                              {h.status}
                            </span>
                          </button>
                          <p className="text-[var(--ls-ink-secondary)]">{h.summary}</p>
                          <div className="flex flex-wrap gap-2 font-mono text-[10px] text-[var(--ls-muted)]">
                            <span>{h.actor_kind}</span>
                            {h.tracking_ref ? (
                              <button
                                type="button"
                                onClick={() => h.case_id && onSelectCase(h.case_id)}
                                className="text-[var(--ls-brand)] underline underline-offset-2"
                              >
                                {h.tracking_ref}
                              </button>
                            ) : null}
                            {h.timestamp ? (
                              <span>{new Date(h.timestamp).toLocaleString()}</span>
                            ) : null}
                          </div>
                          {expanded ? (
                            <div className="space-y-0.5 rounded bg-[var(--ls-canvas)] px-2.5 py-1.5 font-mono text-[10px] text-[var(--ls-muted)]">
                              <div>Table: {h.source_table}</div>
                              <div>Record ID: {h.source_id}</div>
                              {h.call_id ? <div>Call ID: {h.call_id}</div> : null}
                            </div>
                          ) : null}
                          {h.link_path ? (
                            <button
                              type="button"
                              onClick={() => navigateSpa(h.link_path!)}
                              className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--ls-link)] hover:underline"
                            >
                              {h.is_tool_receipt
                                ? 'Open run in Execution Explorer'
                                : 'Open record'}
                              <ArrowRight className="h-3 w-3 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                            </button>
                          ) : null}
                        </li>
                      )
                    })}
                  </ul>
                  {onLoadMoreHistory && detail.history.length < detail.history_total ? (
                    <button
                      type="button"
                      onClick={onLoadMoreHistory}
                      className="w-full rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] py-1.5 text-[11px] font-medium text-[var(--ls-ink)]"
                    >
                      Load more ({detail.history.length} of {detail.history_total})
                    </button>
                  ) : null}
                </div>
              )
            ) : null}

            {/* Quiet footer notes for optional/paused adapters (kept honest, never loud banners) */}
            {detail.capabilities.some((c) => c.availability !== 'ready' && c.reason) ? (
              <div className="space-y-1.5 border-t border-[var(--ls-divider)] pt-3">
                <div className="text-[11px] font-medium text-[var(--ls-muted)]">
                  Channel notes
                </div>
                {detail.capabilities
                  .filter((c) => c.availability !== 'ready' && c.reason)
                  .map((cap) => (
                    <div
                      key={`notice-${cap.capability_id}`}
                      role="status"
                      className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)]/80 px-2.5 py-1.5 text-[11px] text-[var(--ls-ink-secondary)]"
                    >
                      <span className="font-medium text-[var(--ls-ink)]">{cap.label}</span>
                      <span className="mx-1 text-[var(--ls-muted)]">·</span>
                      <span>{cap.availability.replace('_', ' ')}</span>
                      <p className="mt-0.5 text-[10.5px]">{cap.reason}</p>
                    </div>
                  ))}
              </div>
            ) : null}
          </div>
        )}
      </div>
    </aside>
  )
}
