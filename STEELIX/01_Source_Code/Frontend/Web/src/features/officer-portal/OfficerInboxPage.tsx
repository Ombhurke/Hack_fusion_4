import React, { useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import {
  Button,
  DataTable,
  Drawer,
  InlineNotice,
  type BadgeTone,
  type ContextualOption,
  type DataTableColumn,
} from '../../components/ui'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { useLocale } from '../../i18n/localeContextState'
import { resolveOfficerTrackingRef } from '../../routes/routeRegistry'
import {
  signOutAndRedirectToLogin,
  subscribeCitizenAuthState,
  getCurrentCitizenSession,
} from '../../services/authService'
import {
  fetchOfficerCorrectionRequests,
  fetchOfficerGrievanceDetail,
  fetchOfficerWorkQueue,
} from '../../services/loksunoApi'
import { StaffScopeContext } from '../../services/staffScopeContext'
import type { OfficerQueueCaseCardItem } from '../../types/officer'
import { navigateSpa } from '../ai-support/tourEngine'
import {
  fetchStaffTriageQueue,
} from '../department-ai/api'
import { fetchEscalations, SlaEscalationPanel } from '../sla-escalation'
import { OfficerCaseWorkspace } from './OfficerCaseWorkspace'
import { OfficerCorrectionQueueSection } from './OfficerCorrectionQueuePage'
import { getOfficerNavItems } from './officerNav'
import { TimeLeftBar } from './officerVisuals'
import { VISUAL_COLORS } from './officerVisualTokens'

const TONE_DOTS: Record<BadgeTone, string> = {
  danger: VISUAL_COLORS.late,
  warning: VISUAL_COLORS.soon,
  info: VISUAL_COLORS.brand,
  success: VISUAL_COLORS.good,
  neutral: VISUAL_COLORS.none,
}

const KindLabel: React.FC<{ row: InboxActionItem }> = ({ row }) => (
  <span className="inline-flex items-center gap-2 whitespace-nowrap text-sm text-[var(--ls-ink-secondary)]">
    <span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ background: TONE_DOTS[row.tone] }} />
    {row.kindLabel}
  </span>
)

const StatusCell: React.FC<{ row: InboxActionItem }> = ({ row }) => (
  <div className="w-32 space-y-1.5">
    <span className={`block text-sm font-medium tabular-nums ${row.tone === 'danger' ? 'text-[var(--ls-state-danger-fg)]' : 'text-[var(--ls-ink)]'}`}>
      {row.statusLabel}
    </span>
    {typeof row.hoursRemaining === 'number' ? <TimeLeftBar hours={row.hoursRemaining} /> : null}
  </div>
)

export type InboxSectionKey =
  | 'all'
  | 'replies'
  | 'triage'
  | 'escalations'
  | 'corrections'

type InboxItemKind =
  | 'triage'
  | 'escalation'
  | 'correction'
  | 'case_reply'

const KIND_PRIORITY: Record<InboxItemKind, number> = {
  escalation: 4,
  correction: 3,
  triage: 2,
  case_reply: 1,
}

function toFriendlyTriageStatus(raw: string | null | undefined): { label: string; tone: BadgeTone } {
  const key = (raw ?? '').trim().toUpperCase()
  if (key === 'VALIDATED') return { label: 'Needs Review', tone: 'info' }
  if (key === 'PROVIDER_FAILURE' || key === 'FAILED') return { label: 'Manual Review', tone: 'warning' }
  if (key === 'LOW_CONFIDENCE') return { label: 'Needs Review', tone: 'warning' }
  if (!key) return { label: 'Needs Review', tone: 'info' }
  return {
    label: key.replaceAll('_', ' ').toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase()),
    tone: 'info',
  }
}

function formatCompactTimestamp(iso: string | null | undefined): string {
  if (!iso) return 'Active'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return 'Active'
  try {
    return d.toLocaleString('en-IN', {
      timeZone: 'Asia/Kolkata',
      day: 'numeric',
      month: 'short',
      hour: 'numeric',
      minute: '2-digit',
    })
  } catch {
    return d.toLocaleDateString('en-IN')
  }
}

interface InboxActionItem {
  key: string
  kind: InboxItemKind
  kindLabel: string
  tone: BadgeTone
  reference: string
  title: string
  detail: string
  statusLabel: string
  timestamp?: string | null
  trackingRef?: string | null
  targetSection: InboxSectionKey
  /** Time left to the deadline, for the bar beside the status. */
  hoursRemaining?: number | null
}

interface FeedFailure {
  source: string
  reason: string
}

function mapUrlToInboxSection(rawView: string | null): InboxSectionKey {
  const key = (rawView ?? '').trim().toLowerCase()
  if (key === 'messages' || key === 'replies' || key === 'citizen_replies' || key === 'my_cases') return 'replies'
  if (key === 'escalations' || key === 'sla' || key === 'urgent') return 'escalations'
  if (key === 'corrections') return 'corrections'
  return 'all'
}

function mapDetailToQueueCard(detail: Awaited<ReturnType<typeof fetchOfficerGrievanceDetail>>): OfficerQueueCaseCardItem {
  return {
    id: detail.id,
    tracking_ref: detail.tracking_ref,
    title: detail.title,
    public_summary: detail.public_summary,
    category_id: detail.category_id,
    category_name: detail.category_name,
    subcategory: detail.subcategory,
    department_id: detail.department_id,
    department_name: detail.department_name,
    jurisdiction_id: detail.jurisdiction_id,
    taluka_name: detail.taluka_name,
    locality: detail.locality,
    canonical_status: detail.canonical_status,
    status_label: detail.status_label,
    priority: detail.priority,
    sla_due_at: detail.sla_due_at,
    assigned_officer_id: detail.assigned_officer_id,
    is_assigned_to_me: detail.is_assigned_to_me,
    is_sensitive: detail.is_sensitive,
    created_at: detail.created_at,
    updated_at: detail.updated_at,
  }
}

export interface OfficerInboxPageProps {
  initialSection?: InboxSectionKey
}

const OfficerInboxContent: React.FC<OfficerInboxPageProps> = ({ initialSection = 'all' }) => {
  useLocale()
  const staffScope = useContext(StaffScopeContext)
  const isAdmin = Boolean(staffScope?.isAdmin)
  const [userEmail, setUserEmail] = useState<string | null>(null)

  const [section, setSection] = useState<InboxSectionKey>(() => {
    if (typeof window === 'undefined') return initialSection
    const path = window.location.pathname
    if (path.startsWith('/officer/corrections')) return 'corrections'
    if (path.startsWith('/officer/escalations')) {
      const p = new URLSearchParams(window.location.search)
      return mapUrlToInboxSection(p.get('tab') ?? p.get('view') ?? 'escalations')
    }
    const params = new URLSearchParams(window.location.search)
    const explicit = params.get('tab') ?? params.get('view')
    const resolved = explicit ? mapUrlToInboxSection(explicit) : initialSection
    return resolved === 'triage' ? 'all' : resolved
  })

  const [feedItems, setFeedItems] = useState<InboxActionItem[]>([])
  const [feedLoading, setFeedLoading] = useState(true)
  const [feedFailures, setFeedFailures] = useState<FeedFailure[]>([])

  const [drawerOpen, setDrawerOpen] = useState(false)
  const [drawerLoading, setDrawerLoading] = useState(false)
  const [drawerError, setDrawerError] = useState<string | null>(null)
  const [selectedCase, setSelectedCase] = useState<OfficerQueueCaseCardItem | null>(null)
  const drawerRequestSeqRef = React.useRef(0)
  const selectedCaseRefRef = React.useRef<string | null>(null)

  useEffect(() => {
    selectedCaseRefRef.current = selectedCase?.tracking_ref ?? null
  }, [selectedCase])

  useEffect(() => {
    let active = true
    void Promise.resolve(getCurrentCitizenSession()).then((s) => {
      if (active) setUserEmail(s?.email ?? null)
    })
    const unsub = subscribeCitizenAuthState((s) => {
      if (active) setUserEmail(s?.email ?? null)
    })
    return () => {
      active = false
      if (typeof unsub === 'function') unsub()
    }
  }, [])

  const openGrievanceCase = useCallback(
    async (trackingRefOrId: string, opts?: { silent?: boolean }) => {
      const seq = ++drawerRequestSeqRef.current
      if (!opts?.silent) {
        setDrawerOpen(true)
        setDrawerLoading(true)
        setDrawerError(null)
      }
      try {
        const detail = await fetchOfficerGrievanceDetail(trackingRefOrId)
        if (seq !== drawerRequestSeqRef.current) return
        setSelectedCase(mapDetailToQueueCard(detail))
        setDrawerError(null)
      } catch (err) {
        if (seq !== drawerRequestSeqRef.current) return
        if (!opts?.silent) {
          setSelectedCase(null)
          setDrawerError(
            err instanceof Error ? err.message : 'Unable to load authorized case detail.',
          )
        }
      } finally {
        if (seq === drawerRequestSeqRef.current && !opts?.silent) {
          setDrawerLoading(false)
        }
      }
    },
    [],
  )

  useEffect(() => {
    if (typeof window === 'undefined') return
    const refParam = resolveOfficerTrackingRef(window.location.pathname, window.location.search)
    if (!refParam) return
    const timer = window.setTimeout(() => {
      void openGrievanceCase(refParam)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [openGrievanceCase])

  const loadUnifiedInboxFeeds = useCallback(async () => {
    setFeedLoading(true)
    const collected: InboxActionItem[] = []
    const failures: FeedFailure[] = []

    const tasks: Array<{ name: string; run: () => Promise<InboxActionItem[]> }> = [
      {
        name: 'Cases to Review',
        run: async () => {
          const res = await fetchStaffTriageQueue('needs_review')
          return (res.items ?? []).map((item) => {
            const friendly = toFriendlyTriageStatus(item.validation_outcome)
            return {
              key: `triage:${item.id}`,
              kind: 'triage' as const,
              kindLabel: 'Needs Review',
              tone: friendly.tone,
              reference: item.tracking_ref,
              title: item.grievance_title,
              detail:
                item.review_reasons.join(', ') ||
                `Suggested category: ${item.recommended_category_id || item.current_category_id}`,
              statusLabel: friendly.label,
              timestamp: item.updated_at,
              trackingRef: item.tracking_ref,
              targetSection: 'triage' as const,
            }
          })
        },
      },
      {
        name: 'Urgent Cases',
        run: async () => {
          const res = await fetchEscalations()
          return (res.items ?? []).map((item) => {
            const hrs = typeof item.hours_remaining === 'number' && Number.isFinite(item.hours_remaining)
              ? item.hours_remaining
              : null
            return {
              key: `escalation:${item.grievance_id}:${item.escalation_tier ?? 'alert'}`,
              kind: 'escalation' as const,
              kindLabel: 'Urgent',
              tone: hrs !== null && hrs <= 0 ? ('danger' as const) : ('warning' as const),
              reference: item.tracking_ref,
              title: item.title,
              detail: hrs !== null && hrs <= 0 ? 'Past target resolution time' : 'Approaching deadline',
              statusLabel:
                hrs === null
                  ? 'Active'
                  : hrs <= 0
                    ? 'Overdue'
                    : `Due in ${Math.max(1, Math.round(hrs))}h`,
              trackingRef: item.tracking_ref,
              targetSection: 'escalations' as const,
              hoursRemaining: hrs,
            }
          })
        },
      },
      {
        name: 'Correction Requests',
        run: async () => {
          const res = await fetchOfficerCorrectionRequests()
          return (res.requests ?? [])
            .filter((item) => item.status === 'PENDING')
            .map((item) => ({
              key: `correction:${item.id}`,
              kind: 'correction' as const,
              kindLabel: 'Correction',
              tone: 'info' as const,
              reference: item.tracking_ref,
              title: item.correction_reason,
              detail: `${item.changes.length} detail update(s) requested`,
              statusLabel: 'Pending Review',
              timestamp: item.created_at,
              trackingRef: item.tracking_ref,
              targetSection: 'corrections' as const,
            }))
        },
      },
      {
        name: 'My Cases',
        run: async () => {
          const res = await fetchOfficerWorkQueue({
            assigned_scope: 'assigned_to_me',
            sort: 'recently_updated',
            limit: 8,
          })
          return (res.items ?? [])
            .filter((c) => !['CLOSED', 'RESOLVED', 'REJECTED'].includes(c.canonical_status))
            .slice(0, 8)
            .map((c) => ({
              key: `case:${c.id}`,
              kind: 'case_reply' as const,
              kindLabel: 'My Case',
              tone: 'neutral' as const,
              reference: c.tracking_ref,
              title: c.title,
              detail: `${c.department_name} · ${c.locality}`,
              statusLabel: c.status_label,
              timestamp: c.updated_at,
              trackingRef: c.tracking_ref,
              targetSection: 'all' as const,
            }))
        },
      },
    ]

    const results = await Promise.allSettled(tasks.map((task) => task.run()))
    const seenKeys = new Set<string>()

    results.forEach((result, idx) => {
      if (result.status === 'fulfilled') {
        for (const item of result.value) {
          if (!seenKeys.has(item.key)) {
            seenKeys.add(item.key)
            collected.push(item)
          }
        }
      } else {
        failures.push({
          source: tasks[idx].name,
          reason: result.reason instanceof Error ? result.reason.message : 'Unable to load',
        })
      }
    })

    // Deduplicate by grievance reference so each case appears once with its highest-priority action
    const byRef = new Map<string, InboxActionItem>()
    for (const item of collected) {
      const groupKey = item.trackingRef ? `ref:${item.trackingRef}` : item.key
      const existing = byRef.get(groupKey)
      if (!existing) {
        byRef.set(groupKey, item)
        continue
      }
      const nextPrio = KIND_PRIORITY[item.kind]
      const prevPrio = KIND_PRIORITY[existing.kind]
      const nextTs = item.timestamp ? Date.parse(item.timestamp) : 0
      const prevTs = existing.timestamp ? Date.parse(existing.timestamp) : 0
      if (nextPrio > prevPrio || (nextPrio === prevPrio && nextTs > prevTs)) {
        byRef.set(groupKey, item)
      }
    }

    const deduped = Array.from(byRef.values())
    deduped.sort((a, b) => {
      const ta = a.timestamp ? Date.parse(a.timestamp) : 0
      const tb = b.timestamp ? Date.parse(b.timestamp) : 0
      return tb - ta
    })

    setFeedItems(deduped)
    setFeedFailures(failures)
    setFeedLoading(false)
  }, [])

  useEffect(() => {
    if (section !== 'all' && section !== 'replies') return
    const timer = window.setTimeout(() => {
      void loadUnifiedInboxFeeds()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [section, loadUnifiedInboxFeeds])

  const selectorOptions = useMemo<ContextualOption[]>(
    () => [
      { value: 'all', label: 'All' },
      { value: 'replies', label: 'My Cases' },
      { value: 'escalations', label: 'Urgent' },
      { value: 'corrections', label: 'Corrections' },
    ],
    [],
  )

  const visibleItems = section === 'replies' ? feedItems.filter((item) => item.kind === 'case_reply') : feedItems
  const hasTimestamps = visibleItems.some((item) => item.timestamp)
  const columns: DataTableColumn<InboxActionItem>[] = useMemo(
    () => [
      {
        id: 'subject',
        header: 'Summary',
        renderCell: (row) => (
          <div className="min-w-0 max-w-3xl">
            <div className="truncate text-base font-medium text-[var(--ls-ink)]">{row.title}</div>
            <div className="mt-0.5 text-xs tabular-nums text-[var(--ls-muted)]">{row.reference}</div>
          </div>
        ),
      },
      { id: 'type', header: 'Type', renderCell: (row) => <KindLabel row={row} /> },
      { id: 'status', header: 'Status', renderCell: (row) => <StatusCell row={row} /> },
      // Only worth a column when at least one row has a time to show.
      ...(hasTimestamps
        ? [
            {
              id: 'updated',
              header: 'Updated',
              renderCell: (row: InboxActionItem) => (
                <span className="whitespace-nowrap text-sm tabular-nums text-[var(--ls-muted)]">
                  {formatCompactTimestamp(row.timestamp)}
                </span>
              ),
            },
          ]
        : []),
    ],
    [hasTimestamps],
  )

  const handleRowActivate = (row: InboxActionItem) => {
    if (row.trackingRef) {
      void openGrievanceCase(row.trackingRef)
      return
    }
    setSection(row.targetSection)
  }

  return (
    <WorkspaceShell
      workspaceLabel="OFFICER"
      title="Inbox"
      subtitle="Cases waiting for your review or action."
      navItems={getOfficerNavItems('/officer/inbox', { isAdmin })}
      userLabel={userEmail}
      onSignOut={() => void signOutAndRedirectToLogin()}
      showEmergencyCall={false}
      lockedViewport
      headerAction={
        <div className="flex flex-wrap items-center gap-2">
          {section === 'all' && (
            <Button
              size="md"
              variant="secondary"
              loading={feedLoading}
              onClick={() => void loadUnifiedInboxFeeds()}
            >
              Refresh
            </Button>
          )}
          <Button
            size="md"
            variant="primary"
            onClick={() => navigateSpa('/officer/grievances')}
          >
            Browse Grievances
          </Button>
        </div>
      }
    >
      <div className="flex min-h-0 flex-1 flex-col gap-3">
        {/* Readable horizontal source tabs (keeps all sources discoverable without scrolling) */}
        <div
          role="tablist"
          aria-label="Inbox source filter"
          className="flex shrink-0 items-center gap-6 overflow-x-auto border-b border-[var(--ls-divider)] pb-px"
        >
          {selectorOptions.map((opt) => {
            const active = section === opt.value
            return (
              <button
                key={opt.value}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setSection(opt.value as InboxSectionKey)}
                className={`-mb-px inline-flex min-h-[44px] shrink-0 items-center gap-2 whitespace-nowrap border-b-2 px-1 py-2 text-sm font-medium transition-colors ${
                  active
                    ? 'border-[var(--ls-brand)] text-[var(--ls-brand)]'
                    : 'border-transparent text-[var(--ls-ink-secondary)] hover:text-[var(--ls-ink)]'
                }`}
              >
                {opt.label}
                {active && !feedLoading && (opt.value === 'all' || opt.value === 'replies') ? (
                  <span aria-hidden="true" className="tabular-nums text-[var(--ls-muted)]">{visibleItems.length}</span>
                ) : null}
              </button>
            )
          })}
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
        {(section === 'all' || section === 'replies') && (
          <div className="space-y-3">
            {feedFailures.length > 0 && (
              <InlineNotice
                tone="warning"
                title="Some sources could not load"
                description={feedFailures.map((f) => `${f.source}: ${f.reason}`).join(' · ')}
              />
            )}

            {/* Mobile stacked card presentation preventing horizontal cutoff on narrow screens */}
            {!feedLoading && visibleItems.length > 0 ? (
              <ul
                aria-label="Unified actionable officer inbox cards"
                className="space-y-2.5 md:hidden"
              >
                {visibleItems.map((row) => (
                  <li key={`m-${row.key}`}>
                    <button
                      type="button"
                      onClick={() => handleRowActivate(row)}
                      className="min-h-[44px] w-full space-y-2 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 text-left transition-colors hover:bg-[var(--ls-hover)]"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <KindLabel row={row} />
                        <StatusCell row={row} />
                      </div>
                      <p className="break-words text-base font-medium text-[var(--ls-ink)]">
                        {row.title}
                      </p>
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs tabular-nums text-[var(--ls-muted)]">
                        <span>{row.reference}</span>
                        {row.timestamp ? <span>{formatCompactTimestamp(row.timestamp)}</span> : null}
                      </div>
                    </button>
                  </li>
                ))}
              </ul>
            ) : null}

            <div
              className={
                !feedLoading && visibleItems.length > 0
                  ? 'hidden md:block'
                  : 'block'
              }
            >
              <DataTable
                ariaLabel="Unified actionable officer inbox"
                columns={columns}
                rows={visibleItems}
                getRowKey={(r) => r.key}
                onRowActivate={handleRowActivate}
                loading={feedLoading}
                loadingState={
                  <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6 text-base text-[var(--ls-muted)]">
                    Loading your inbox…
                  </div>
                }
                emptyState={
                  feedFailures.length > 0 ? (
                    <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-8 text-center">
                      <p className="text-base font-medium text-[var(--ls-ink)]">
                        Couldn’t load your inbox
                      </p>
                      <p className="mt-1.5 text-sm text-[var(--ls-muted)]">
                        Try refreshing in a moment.
                      </p>
                    </div>
                  ) : (
                    <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-8 text-center">
                      <p className="text-base font-medium text-[var(--ls-ink)]">
                        You’re all caught up
                      </p>
                      <p className="mt-1.5 text-sm text-[var(--ls-muted)]">
                        New cases, urgent alerts, and correction requests will appear here.
                      </p>
                    </div>
                  )
                }
              />
            </div>
          </div>
        )}

        {section === 'escalations' && <SlaEscalationPanel />}

        {section === 'corrections' && <OfficerCorrectionQueueSection />}
        </div>
      </div>

      <Drawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        size="xl"
        title={selectedCase ? `${selectedCase.tracking_ref} · ${selectedCase.title}` : 'Case Review'}
        description="Review details, update status, or reply to the citizen."
      >
        {drawerLoading && (
          <div className="p-4 text-base text-[var(--ls-muted)]">Loading grievance record…</div>
        )}
        {drawerError && (
          <InlineNotice tone="danger" title="Unable to open grievance" description={drawerError} />
        )}
        {!drawerLoading && !drawerError && selectedCase && (
          <div className="space-y-4">
            <div className="flex justify-end">
              <Button
                size="sm"
                variant="secondary"
                onClick={() =>
                  navigateSpa(
                    `/officer/grievances/${encodeURIComponent(selectedCase.tracking_ref)}`,
                  )
                }
              >
                Open Full Case
              </Button>
            </div>
            <OfficerCaseWorkspace
              item={selectedCase}
              onClose={() => setDrawerOpen(false)}
              onCaseUpdated={() => {
                const activeRef = selectedCaseRefRef.current
                if (activeRef) {
                  void openGrievanceCase(activeRef, { silent: true })
                }
                void loadUnifiedInboxFeeds()
              }}
            />
          </div>
        )}
      </Drawer>
    </WorkspaceShell>
  )
}

export const OfficerInboxPage: React.FC<OfficerInboxPageProps> = ({ initialSection = 'all' }) => {
  return (
    <AccessibilityProvider>
      <LocaleProvider>
        <OfficerInboxContent initialSection={initialSection} />
      </LocaleProvider>
    </AccessibilityProvider>
  )
}
