import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { Button, InlineNotice } from '../../components/ui'
import {
  NavIconActivity,
  NavIconHome,
  NavIconInbox,
  NavIconPerformance,
  NavIconSettings,
} from '../../components/NavIcons'
import { WorkspaceShell, type WorkspaceNavItem } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import {
  processAuthCallbackAndRestoreSession,
  signOutAndRedirectToLogin,
  subscribeCitizenAuthState,
  type CitizenAuthSession,
} from '../../services/authService'
import { CitizenLoginPage } from '../public/AuthPages'
import { deriveStationStates, workflowStage, type StationId } from './agenticEventMapper'
import { getOfficerUserMenuItems } from './officerNav'
import { OfficerShellSkeleton } from './OfficerSkeleton'
import type { Pick } from './operations/cityEngine'
import { MAPS } from './operations/cityMap'
import { CityFiltersBar } from './operations/CityFiltersBar'
import {
  createAnimationGate, crewOnSite, currentStage, filterCases, isWorking, mapOf, NO_FILTERS, placeCases, type CityFilters,
} from './operations/cityModel'
import { CivicCity, type CityHandle } from './operations/CivicCity'
import { EventRow, ExecutionExplorer } from './operations/ExecutionExplorer'
import { NO_EXPLORER_FILTERS, type ExplorerFilters } from './operations/explorerFilters'
import { CaseList, GrievanceInspector, ElsewherePanel, GroupInspector, LifecycleBar, ObjectInspector } from './operations/Inspectors'
import { ManagerAgentPanel } from './operations/ManagerAgentPanel'
import { MetricsPanel } from './operations/MetricsPanel'
import { fetchExecution, OperationsApiError, type Execution, type OperationsEvent } from './operations/operationsApi'
import { Age, Empty, Panel, SyncBadge } from './operations/parts'
import { ReplayBar } from './operations/ReplayBar'
import { useReplay } from './operations/replayClock'
import { SystemsPanel } from './operations/SystemsPanel'
import { useOperationsFeed } from './operations/useOperationsFeed'

const TABS = [
  ['city', 'City operations'],
  ['manager', 'Manager Agent'],
  ['explorer', 'Execution Explorer'],
  ['metrics', 'Metrics'],
  ['systems', 'Systems'],
] as const
type Tab = (typeof TABS)[number][0]

const prefersReducedMotion = () =>
  typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches

export const AgenticCommandCenterContent: React.FC = () => {
  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState(true)
  useEffect(() => {
    let active = true
    void processAuthCallbackAndRestoreSession().then((res) => {
      if (!active) return
      setAuthSession(res.session)
      setAuthChecking(false)
    })
    const unsubscribe = subscribeCitizenAuthState((next) => { if (active) setAuthSession(next) })
    return () => { active = false; unsubscribe() }
  }, [])
  const signedIn = Boolean(authSession?.isAuthenticated)

  // Live data, replay, selection, filters and camera are separate states on purpose.
  const [tab, setTab] = useState<Tab>('city')
  const [paused, setPaused] = useState(false)
  const [motion, setMotion] = useState(() => !prefersReducedMotion())
  const [filters, setFilters] = useState<CityFilters>(NO_FILTERS)
  const [explorer, setExplorer] = useState<ExplorerFilters>(NO_EXPLORER_FILTERS)
  const [selection, setSelection] = useState<Pick | null>(null)
  const [chosenMap, setChosenMap] = useState<string | null>(null)
  const [group, setGroup] = useState<string[] | null>(null)
  const [stage, setStage] = useState<StationId | null>(null)
  const [incidentId, setIncidentId] = useState<string | null>(null)
  const [executions, setExecutions] = useState<Record<string, Execution | string>>({})

  const city = useRef<CityHandle | null>(null)
  const [gate] = useState(createAnimationGate)
  const replayActive = useRef(false)
  const onNewEvents = useCallback((events: OperationsEvent[]) => {
    const fresh = gate(events)
    if (!replayActive.current) for (const e of fresh.slice(-8)) city.current?.play(e)
  }, [gate])
  const feed = useOperationsFeed({ enabled: signedIn, paused, onNewEvents })
  const version = feed.events.at(-1)?.event_id ?? ''

  const cases = useMemo(() => feed.city?.grievances ?? [], [feed.city])
  const selectedId = selection?.kind === 'grievance' ? selection.id : null
  const selected = cases.find((c) => c.grievance_id === selectedId) ?? null
  const visible = useMemo(() => {
    const list = filterCases(cases, filters)
    return selected && !list.includes(selected) ? [...list, selected] : list
  }, [cases, filters, selected])

  // A selected case opens its own map. Otherwise the user's choice counts, then the busiest map.
  const onMap = useMemo(() => MAPS.map((m) => visible.filter((c) => mapOf(c) === m).length), [visible])
  const map = (selected && mapOf(selected)) ?? MAPS.find((m) => m.id === chosenMap) ?? MAPS[onMap.indexOf(Math.max(...onMap))]

  // Full history of the selected grievance, or of the one named in the Explorer.
  const reference = tab === 'explorer' ? explorer.grievance || null : selected?.tracking_ref ?? null
  const caseVersion = feed.events.filter((e) => e.tracking_ref === reference).at(-1)?.event_id ?? ''
  useEffect(() => {
    if (!signedIn || !reference || reference.length < 3) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      fetchExecution(reference, controller.signal)
        .then((x) => setExecutions({ [reference]: x }))
        .catch((e: unknown) => {
          if (controller.signal.aborted) return
          const text = e instanceof OperationsApiError && e.status === 404 ? 'not found in your scope.' : e instanceof Error ? e.message : 'request failed.'
          setExecutions((old) => (typeof old[reference] === 'object' ? old : { [reference]: text }))
        })
    }, tab === 'explorer' ? 350 : 0)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [signedIn, reference, caseVersion, tab])
  const loaded = reference ? executions[reference] : undefined
  const execution = typeof loaded === 'object' ? loaded : null
  const executionError = typeof loaded === 'string' ? loaded : null

  const history = useMemo(
    () => (selected ? (execution?.grievance_id === selected.grievance_id ? execution.events : selected.recent_events) : feed.events),
    [selected, execution, feed.events],
  )
  const replay = useReplay(history.length)
  const { active: replaying, index: replayIndex, exit: exitReplay } = replay
  useEffect(() => { replayActive.current = replaying }, [replaying])
  const played = useMemo(() => (replaying ? history.slice(0, replayIndex + 1) : history), [replaying, replayIndex, history])
  useEffect(() => {
    if (replaying && history[replayIndex]) city.current?.play(history[replayIndex])
  }, [replaying, replayIndex, history])

  const crews = useMemo(() => {
    if (!replaying) return new Set(cases.filter(isWorking).map((c) => c.grievance_id))
    const byCase = new Map<string, OperationsEvent[]>()
    for (const e of played) byCase.set(e.grievance_id, [...(byCase.get(e.grievance_id) ?? []), e])
    return new Set([...byCase].filter(([, events]) => crewOnSite(events)).map(([id]) => id))
  }, [replaying, played, cases])

  const states = useMemo(() => deriveStationStates(selected ? played : []), [selected, played])
  const liveStage = selected ? currentStage(played) : null

  const pick = useCallback((next: Pick, add = false) => {
    exitReplay()
    setStage(null)
    if (next.kind === 'grievance' && (group || add)) {
      const held = group ?? (selectedId ? [selectedId] : [])
      setGroup(held.includes(next.id) ? held.filter((id) => id !== next.id) : [...held, next.id])
      setSelection(null)
      return
    }
    setGroup(null)
    setSelection(next)
  }, [exitReplay, group, selectedId])
  const select = useCallback((ids: string[] | null) => { exitReplay(); setStage(null); setSelection(null); setGroup(ids) }, [exitReplay])
  const clear = useCallback(() => select(null), [select])
  const showCase = (id: string) => { select(null); setTab('city'); setSelection({ kind: 'grievance', id }) }
  const openIncident = (id: string) => { setIncidentId(id); setTab('manager') }
  const openTab = (next: Tab) => {
    if (next === 'explorer' && selected) setExplorer((f) => ({ ...f, grievance: selected.tracking_ref }))
    if (next !== 'city') exitReplay()
    if (next !== 'manager') setIncidentId(null)
    setTab(next)
  }
  const pickStage = (id: StationId) => {
    setStage(stage === id ? null : id)
    if (replaying) {
      const at = history.findIndex((e) => workflowStage(e) === id)
      if (at >= 0) replay.seek(at)
    }
  }

  const frame = useRef<HTMLDivElement | null>(null)
  const [fullscreen, setFullscreen] = useState(false)
  useEffect(() => {
    const sync = () => setFullscreen(document.fullscreenElement === frame.current)
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !document.fullscreenElement) setFullscreen(false)
    }
    document.addEventListener('fullscreenchange', sync)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('fullscreenchange', sync)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [])
  const toggleFullscreen = () => {
    if (document.fullscreenElement === frame.current) void document.exitFullscreen()
    else if (fullscreen) setFullscreen(false)
    // Some browsers have no element fullscreen; a fixed layout does the same job there.
    else if (frame.current?.requestFullscreen) frame.current.requestFullscreen().catch(() => setFullscreen(true))
    else setFullscreen(true)
  }

  if (authChecking) return <OfficerShellSkeleton label="Loading the operations command centre..." activePath="/officer/agentic" />
  if (!signedIn || !authSession) {
    return <div className="min-h-screen bg-[var(--ls-surface-paper)]"><CitizenLoginPage initialMode="officer" /></div>
  }

  const incidents = feed.incidents?.items ?? []
  const caseIncidents = incidents.filter((i) => i.grievance_id === selectedId && i.condition_active && i.status !== 'RESOLVED')
  const linked = selected?.shared_incident_id ? cases.filter((c) => c.shared_incident_id === selected.shared_incident_id) : []
  const departments = [...new Map(cases.map((c) => [c.department_id, c.department_name]))].map(([id, name]) => ({ id, name }))
  const headline = (feed.overview?.metrics ?? []).slice(0, 6)
  const attention = visible.filter((c) => c.incident_count || c.pending_approvals || c.evidence.pending_review)
  const scopeName = selected ? selected.tracking_ref : 'the city'

  const shortMetricLabel = (label: string) => {
    const l = label.toLowerCase()
    if (l.includes('active workflow')) return 'Active'
    if (l.includes('waiting for a person')) return 'Needs review'
    return label
  }

  const agenticNavItems: WorkspaceNavItem[] = [
    {
      id: 'agentic_city',
      label: 'City operations',
      active: tab === 'city',
      icon: React.createElement(NavIconHome),
      onClick: () => openTab('city'),
    },
    {
      id: 'agentic_manager',
      label: 'Manager Agent',
      active: tab === 'manager',
      icon: React.createElement(NavIconInbox),
      onClick: () => openTab('manager'),
    },
    {
      id: 'agentic_explorer',
      label: 'Execution Explorer',
      active: tab === 'explorer',
      icon: React.createElement(NavIconActivity),
      onClick: () => openTab('explorer'),
    },
    {
      id: 'agentic_metrics',
      label: 'Metrics',
      active: tab === 'metrics',
      icon: React.createElement(NavIconPerformance),
      onClick: () => openTab('metrics'),
    },
    {
      id: 'agentic_systems',
      label: 'Systems',
      active: tab === 'systems',
      icon: React.createElement(NavIconSettings),
      onClick: () => openTab('systems'),
    },
  ]

  return (
    <WorkspaceShell
      workspaceLabel="AGENTIC OPERATIONS"
      title="Agentic Operations Command Center"
      subtitle="Every active grievance in one city. The AI advises and officers decide."
      navItems={agenticNavItems}
      userMenuItems={getOfficerUserMenuItems()}
      userLabel={authSession.email}
      onSignOut={() => void signOutAndRedirectToLogin('/officer/agentic')}
      showEmergencyCall={false}
    >
      <div className="space-y-4">
        <section
          aria-label="Sync and key figures"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-4 py-2.5"
        >
          {/* Sync status */}
          <div className="flex shrink-0 items-center gap-2 text-xs text-[var(--ls-muted)]">
            {paused ? (
              <span className="inline-flex items-center rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2.5 py-0.5 font-semibold text-[var(--ls-ink)]">
                Paused
              </span>
            ) : (
              <SyncBadge status={feed.status} />
            )}
            <span className="whitespace-nowrap">
              {feed.lastSyncedAt ? (
                <>Synced <Age at={new Date(feed.lastSyncedAt).toISOString()} /></>
              ) : (
                'Not synced yet'
              )}
            </span>
          </div>

          {/* Concise divided metrics */}
          <dl className="flex min-w-0 flex-1 flex-wrap items-center justify-center gap-y-2 sm:justify-start lg:justify-center">
            {headline.map((m, idx) => (
              <div
                key={m.key}
                title={`${m.label} — Source: ${m.source} (${m.status})`}
                className={`flex items-baseline gap-2 px-3.5 ${
                  idx > 0 ? 'border-l border-[var(--ls-divider)]' : ''
                }`}
              >
                <dt className="whitespace-nowrap text-xs text-[var(--ls-muted)]">
                  {shortMetricLabel(m.label)}
                </dt>
                <dd className="text-sm font-semibold tabular-nums text-[var(--ls-ink)]">
                  {m.value ?? '—'}
                </dd>
              </div>
            ))}
          </dl>

          {/* Compact aligned controls (Manual/Agentic switcher already lives in header) */}
          <div className="flex shrink-0 items-center gap-2">
            <Button
              size="sm"
              variant="secondary"
              onClick={() => setPaused((v) => !v)}
            >
              {paused ? 'Resume' : 'Pause'}
            </Button>
            <Button
              size="sm"
              variant="secondary"
              loading={feed.syncing}
              onClick={() => void feed.refresh()}
            >
              Refresh
            </Button>
          </div>
        </section>

        {feed.denied ? (
          <InlineNotice tone="warning" description="Your account cannot read operations data. Sign in again or ask an administrator for an active assignment." />
        ) : feed.errors.length ? (
          <InlineNotice tone="danger" title="Some data did not refresh" description={`${feed.errors.join('. ')}. The last confirmed data stays on screen and the next try is automatic.`} />
        ) : null}
        {feed.city?.scope_truncated ? <InlineNotice tone="warning" description="Your scope holds more records than one view can load. Counts cover the loaded part only." /> : null}
        {feed.city && feed.city.returned < feed.city.total_in_scope ? <InlineNotice tone="info" description={`The city shows ${feed.city.returned} of ${feed.city.total_in_scope} grievances, most urgent first.`} /> : null}

        <div role="tablist" aria-label="Command centre views" className="flex gap-1 overflow-x-auto border-b border-[var(--ls-divider)]"
          onKeyDown={(e) => {
            const move = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0
            if (!move) return
            const next = TABS[(TABS.findIndex(([id]) => id === tab) + move + TABS.length) % TABS.length][0]
            openTab(next)
            document.getElementById(`ops-tab-${next}`)?.focus()
          }}
        >
          {TABS.map(([id, label]) => (
            <button key={id} id={`ops-tab-${id}`} type="button" role="tab" aria-selected={tab === id} aria-controls="ops-panel" tabIndex={tab === id ? 0 : -1} onClick={() => openTab(id)}
              className={`min-h-11 whitespace-nowrap border-b-2 px-3 text-sm font-medium ${tab === id ? 'border-[var(--ls-brand)] text-[var(--ls-brand)]' : 'border-transparent text-[var(--ls-muted)] hover:text-[var(--ls-ink)]'}`}>
              {label}
            </button>
          ))}
        </div>

        <div id="ops-panel" role="tabpanel" aria-labelledby={`ops-tab-${tab}`}>
          {tab === 'city' ? (
            <div className="space-y-4">
              <div role="group" aria-label="Map" className="flex flex-wrap gap-2">
                {MAPS.map((m, i) => (
                  <button
                    key={m.id} type="button" aria-pressed={m === map}
                    onClick={() => { if (m !== map) clear(); setChosenMap(m.id) }}
                    className={`min-h-10 rounded-[var(--ls-radius-control)] border px-4 text-sm font-semibold ${m === map ? 'border-[var(--ls-brand)] bg-[var(--ls-brand)] text-[var(--ls-on-brand)]' : 'border-[var(--ls-border-strong)] bg-[var(--ls-surface)] text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]'}`}
                  >
                    {m.name} <span className="font-normal">({onMap[i]} here)</span>
                  </button>
                ))}
              </div>
              <CityFiltersBar cases={cases} value={filters} shown={visible.length} onChange={setFilters} />
              <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
                <div className="min-w-0 space-y-4">
                  <div
                    ref={frame}
                    className={
                      fullscreen
                        ? 'fixed inset-0 z-50 h-screen w-screen bg-[var(--ls-canvas)]'
                        : 'h-[min(72vh,680px)] min-h-[440px]'
                    }
                  >
                    <CivicCity
                      key={map.id}
                      ref={city}
                      map={map}
                      cases={visible}
                      all={cases}
                      crews={crews}
                      selectedId={selectedId}
                      motion={motion}
                      onMotionChange={setMotion}
                      fullscreen={fullscreen}
                      onToggleFullscreen={toggleFullscreen}
                      group={group}
                      onGroup={select}
                      onPick={pick}
                      onClearSelection={clear}
                      banner={replaying ? 'Replay of recorded history. Not live.' : null}
                    />
                  </div>
                  <Panel title={selected ? `Lifecycle of ${selected.tracking_ref}` : 'Lifecycle and replay'} note={selected ? undefined : 'Select a grievance to see its nine stages.'}>
                    {selected ? <LifecycleBar states={states} selected={stage ?? liveStage} onSelect={pickStage} /> : null}
                    <div className={selected ? 'mt-4 border-t border-[var(--ls-divider)] pt-3' : ''}>
                      <ReplayBar events={history} replay={replay} scope={scopeName} incomplete={Boolean(selected ? !execution || execution.history_truncated || execution.unavailable_sources.length : feed.events.length)} />
                    </div>
                  </Panel>
                  <Panel title={selected ? `Activity of ${selected.tracking_ref}` : 'Recent activity'} note={replaying ? 'Up to the replay position.' : undefined}>
                    {played.length ? (
                      <ul className="max-h-80 divide-y divide-[var(--ls-divider)] overflow-y-auto rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)]">
                        {played.slice(-40).reverse().map((e, i) => <EventRow key={e.event_id} event={e} current={replaying && i === 0} onSelectCase={selected ? undefined : (id) => pick({ kind: 'grievance', id })} />)}
                      </ul>
                    ) : <Empty>{feed.lastSyncedAt ? 'No event is recorded.' : 'Waiting for the first sync.'}</Empty>}
                  </Panel>
                </div>
                <aside aria-label="Operational details" className="min-w-0">
                  {group ? (
                    <GroupInspector cases={cases.filter((c) => group.includes(c.grievance_id))} onOpen={showCase} onRemove={(id) => setGroup(group.filter((x) => x !== id))} onClose={clear} />
                  ) : selected ? (
                    <GrievanceInspector key={selected.grievance_id} record={selected} execution={execution} executionError={executionError} incidents={caseIncidents} linked={linked} onShowLinked={() => select(linked.map((c) => c.grievance_id))} replaying={replaying} onOpenIncident={openIncident} onClose={clear} />
                  ) : selection && selection.kind !== 'grievance' ? (
                    <ObjectInspector pick={selection} cases={cases} placed={placeCases(cases, map).placed} incidents={incidents} overview={feed.overview} onSelectCase={(id) => pick({ kind: 'grievance', id })} onClose={clear} />
                  ) : (
                    <div className="space-y-4">
                      <Panel title="Needs attention" note={`${attention.length} with an incident, pending approval or evidence to review.`}>
                        {attention.length ? <CaseList cases={attention.slice(0, 40)} onSelect={(id) => pick({ kind: 'grievance', id })} /> : <Empty>{feed.city ? 'Nothing needs attention in this view.' : 'Grievances have not loaded.'}</Empty>}
                      </Panel>
                      <ElsewherePanel cases={visible} map={map} onSelect={(id) => pick({ kind: 'grievance', id })} />
                      <Panel title="Manager Agent" action={<button type="button" onClick={() => openTab('manager')} className="text-xs font-semibold text-[var(--ls-brand)] hover:underline">Open</button>}>
                        {feed.briefing ? <ul className="space-y-1.5 text-xs text-[var(--ls-ink)]">{feed.briefing.summary.map((s) => <li key={s}>{s}</li>)}</ul> : <Empty>The briefing has not loaded.</Empty>}
                      </Panel>
                    </div>
                  )}
                </aside>
              </div>
            </div>
          ) : tab === 'manager' ? (
            <ManagerAgentPanel key={incidentId ?? 'all'} incidents={feed.incidents} briefing={feed.briefing} overview={feed.overview} focusId={incidentId} onSelectCase={showCase} onChanged={feed.refresh} />
          ) : tab === 'explorer' ? (
            <div className="space-y-4">
              {executionError ? <InlineNotice tone="warning" description={`Execution detail for ${reference}: ${executionError}`} /> : null}
              <ExecutionExplorer filters={explorer} onFilters={setExplorer} departments={departments} version={version} execution={execution} onSelectCase={showCase} />
            </div>
          ) : tab === 'metrics' ? <MetricsPanel /> : <SystemsPanel overview={feed.overview} version={version} />}
        </div>
      </div>
    </WorkspaceShell>
  )
}

export const AgenticCommandCenterPage: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <AgenticCommandCenterContent />
    </LocaleProvider>
  </AccessibilityProvider>
)
