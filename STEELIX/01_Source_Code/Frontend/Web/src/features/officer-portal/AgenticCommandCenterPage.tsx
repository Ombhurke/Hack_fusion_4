import React, { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { Button, InlineNotice } from '../../components/ui'
import { WorkspaceShell, type WorkspaceNavItem } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import {
  processAuthCallbackAndRestoreSession,
  signOutAndRedirectToLogin,
  subscribeCitizenAuthState,
  type CitizenAuthSession,
} from '../../services/authService'
import { CitizenLoginPage } from '../public/AuthPages'
import { deriveStationStates, hasRejectionOrReassignment, workflowStage, type StationId } from './agenticEventMapper'
import { caseStations, currentStation, nextStep } from './caseProgress'
import { useCaseWorkflow } from './useCaseWorkflow'
import { followLiveCase } from './workflowPlayback'
import { getAgenticNavItems, getOfficerUserMenuItems } from './officerNav'
import { OfficerShellSkeleton } from './OfficerSkeleton'
import type { Pick } from './operations/cityEngine'
import { useCaseLocations } from './operations/caseLocations'
import { MAPS } from './operations/cityMap'
import {
  createAnimationGate, crewOnSite, currentStage, isWorking, mapOf, nearbyCases, placeCases,
} from './operations/cityModel'
import { CivicCity, type CityHandle } from './operations/CivicCity'
import { NandedTalukaMap } from './operations/NandedTalukaMap'
import { EventRow } from './operations/ExecutionExplorer'
import { CaseList, GrievanceInspector, ElsewherePanel, GroupInspector, LifecycleBar, ObjectInspector } from './operations/Inspectors'
import { fetchExecution, OperationsApiError, type Execution, type OperationsEvent } from './operations/operationsApi'
import { Age, Empty, Panel, SyncBadge } from './operations/parts'
import { ReplayBar } from './operations/ReplayBar'
import { useReplay } from './operations/replayClock'
import { mergeEvents, useOperationsFeed } from './operations/useOperationsFeed'

const AgenticDigitalTwin3D = lazy(() => import('./AgenticDigitalTwin3D'))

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
  const [paused, setPaused] = useState(false)
  const [motion, setMotion] = useState(() => !prefersReducedMotion())
  const [selection, setSelection] = useState<Pick | null>(null)
  const [chosenMap, setChosenMap] = useState<string | null>(null)
  // Off at first, so that the number on a map's tab is the number of issues that it shows.
  const [cityOnly, setCityOnly] = useState(false)
  const [group, setGroup] = useState<string[] | null>(null)
  const [stage, setStage] = useState<StationId | null>(null)
  const [executions, setExecutions] = useState<Record<string, Execution | string>>({})

  const city = useRef<CityHandle | null>(null)
  const [gate] = useState(createAnimationGate)
  const replayActive = useRef(false)
  const onNewEvents = useCallback((events: OperationsEvent[]) => {
    const fresh = gate(events)
    if (!replayActive.current) for (const e of fresh.slice(-8)) city.current?.play(e)
  }, [gate])
  const watch = useRef<string | null>(null)
  const feed = useOperationsFeed({ enabled: signedIn, paused, onNewEvents, watch })

  const cases = useMemo(() => feed.city?.grievances ?? [], [feed.city])
  const selectedId = selection?.kind === 'grievance' ? selection.id : null
  const isWorkflowView = chosenMap === 'workflow'
  const chosen = cases.find((c) => c.grievance_id === selectedId) ?? null
  // The workflow shows the case with live activity until someone chooses one.
  const followedId = useMemo(
    () => (isWorkflowView && !selection && !group ? followLiveCase(feed.events, cases.map((c) => c.grievance_id)) : null),
    [isWorkflowView, selection, group, feed.events, cases],
  )
  const selected = chosen ?? cases.find((c) => c.grievance_id === followedId) ?? null
  const shownId = selected?.grievance_id ?? null
  const visible = cases
  const { located, busy: locating } = useCaseLocations(cases, signedIn)

  // A selected case opens its own map. Otherwise the user's choice counts, then the busiest map.
  const isHotspotMap = chosenMap === 'hotspot'
  // A chosen case outside the small city maps opens the Nanded Map, which has a pin for it.
  const onlyOnTalukaMap = chosen !== null && !isWorkflowView && !isHotspotMap
    && Boolean(chosen.position ?? located.get(chosen.grievance_id)) && !mapOf(chosen, located)
  const isTalukaMap = chosenMap === 'full-taluka' || onlyOnTalukaMap
  const isDistrictMap = isTalukaMap || isHotspotMap
  const onMap = useMemo(() => MAPS.map((m) => visible.filter((c) => mapOf(c, located) === m).length), [visible, located])
  const nearby = useMemo(() => MAPS.map((m) => nearbyCases(visible, m, located).map((p) => p.record)), [visible, located])
  const map = (selected && !isDistrictMap && mapOf(selected, located)) || MAPS.find((m) => m.id === chosenMap) || MAPS[onMap.indexOf(Math.max(...onMap))]

  // Full history of the selected grievance.
  const reference = selected?.tracking_ref ?? null
  useEffect(() => { watch.current = isWorkflowView ? reference : null }, [isWorkflowView, reference])
  const caseVersion = feed.events.filter((e) => e.tracking_ref === reference).at(-1)?.event_id ?? ''
  useEffect(() => {
    if (!signedIn || !reference || reference.length < 3) return
    const controller = new AbortController()
    fetchExecution(reference, controller.signal)
      .then((x) => setExecutions({ [reference]: x }))
      .catch((e: unknown) => {
        if (controller.signal.aborted) return
        const text = e instanceof OperationsApiError && e.status === 404 ? 'not found in your scope.' : e instanceof Error ? e.message : 'request failed.'
        setExecutions((old) => (typeof old[reference] === 'object' ? old : { [reference]: text }))
      })
    return () => { controller.abort() }
  }, [signedIn, reference, caseVersion])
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
  // A replay stays on its case even when another one becomes the busiest.
  if (replaying && followedId) setSelection({ kind: 'grievance', id: followedId })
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

  const selectedLiveEvents = useMemo(
    () => shownId ? feed.events.filter((event) => event.grievance_id === shownId) : [],
    [shownId, feed.events],
  )
  const stageEvents = useMemo(
    () => isWorkflowView && !replaying && selectedLiveEvents.length
      ? mergeEvents(played, selectedLiveEvents, Infinity).events
      : played,
    [isWorkflowView, replaying, played, selectedLiveEvents],
  )
  const caseWorkflow = useCaseWorkflow(isWorkflowView && !replaying ? shownId : null, feed.lastSyncedAt)
  // A replay shows only what was recorded up to its moment. Otherwise the case is shown as it stands now.
  const states = useMemo(
    () => (selected && !replaying ? caseStations(stageEvents, selected, caseWorkflow) : deriveStationStates(selected ? stageEvents : [])),
    [selected, stageEvents, replaying, caseWorkflow],
  )
  const showReassignment = useMemo(() => selected !== null && hasRejectionOrReassignment(stageEvents), [selected, stageEvents])
  const liveStage = !selected ? null : replaying ? currentStage(stageEvents) : currentStation(states)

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
  const showCase = (id: string) => { select(null); setSelection({ kind: 'grievance', id }) }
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
  const caseIncidents = incidents.filter((i) => i.grievance_id === shownId && i.condition_active && i.status !== 'RESOLVED')
  const linked = selected?.shared_incident_id ? cases.filter((c) => c.shared_incident_id === selected.shared_incident_id) : []
  const headline = (feed.overview?.metrics ?? []).slice(0, 6)
  const attention = visible.filter((c) => c.incident_count || c.pending_approvals || c.evidence.pending_review)
  const scopeName = selected ? selected.tracking_ref : 'the city'

  const shortMetricLabel = (label: string) => {
    const l = label.toLowerCase()
    if (l.includes('active workflow')) return 'Active'
    if (l.includes('waiting for a person')) return 'Needs review'
    return label
  }

  const agenticNavItems: WorkspaceNavItem[] = getAgenticNavItems('/officer/agentic').map((item) =>
    item.id === 'agentic_city' ? { ...item, onClick: () => clear() } : item,
  )

  const mapTabClass = (active: boolean) =>
    `min-h-8 rounded-md px-3 text-xs font-semibold ${
      active
        ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)] shadow-xs'
        : 'bg-transparent text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]'
    }`

  return (
    <WorkspaceShell
      workspaceLabel="AGENTIC OPERATIONS"
      title="Operations Center"
      subtitle="Live city view & active grievances."
      navItems={agenticNavItems}
      userMenuItems={getOfficerUserMenuItems()}
      userLabel={authSession.email}
      onSignOut={() => void signOutAndRedirectToLogin('/officer/agentic')}
      showEmergencyCall={false}
    >
      <div className="space-y-3">
        {feed.denied ? (
          <InlineNotice tone="warning" description="Your account cannot read operations data." />
        ) : feed.errors.length ? (
          <InlineNotice tone="danger" title="Refresh failed" description={`${feed.errors.join('. ')}. Showing last synced data.`} />
        ) : null}
        {feed.city?.scope_truncated ? <InlineNotice tone="warning" description="Partial scope loaded." /> : null}
        {feed.city && feed.city.returned < feed.city.total_in_scope ? <InlineNotice tone="info" description={`Showing ${feed.city.returned} of ${feed.city.total_in_scope} cases.`} /> : null}

        <div className="space-y-3">
          {/* Map selector card */}
          <section className="rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div role="group" aria-label="Map" className="inline-flex flex-wrap gap-1 rounded-lg bg-[var(--ls-surface-subtle)] p-1">
                <button
                  type="button"
                  aria-pressed={isTalukaMap}
                  title="Nanded Taluka Street & Satellite Map (Leaflet)"
                  onClick={() => { setChosenMap('full-taluka') }}
                  className={mapTabClass(isTalukaMap)}
                >
                  Nanded Map <span className="ml-1 font-normal opacity-90">({visible.length})</span>
                </button>
                {MAPS.map((m, i) => (
                  <button
                    key={m.id}
                    type="button"
                    aria-pressed={!isWorkflowView && !isDistrictMap && m === map}
                    title={m.name}
                    onClick={() => { if (isDistrictMap || m !== map) clear(); setChosenMap(m.id) }}
                    className={mapTabClass(!isWorkflowView && !isDistrictMap && m === map)}
                  >
                    {m.id === 'nanded' ? 'Nanded City' : m.name.split(',')[0]} <span className="ml-1 font-normal opacity-90">({onMap[i] + nearby[i].length})</span>
                  </button>
                ))}
                <button
                  type="button"
                  aria-pressed={isHotspotMap}
                  title="Real-time Nanded taluka hotspot & condition map"
                  onClick={() => { setChosenMap('hotspot') }}
                  className={mapTabClass(isHotspotMap)}
                >
                  Hotspot Map <span className="ml-1 font-normal opacity-90">({visible.length})</span>
                </button>
                <button
                  type="button"
                  aria-pressed={isWorkflowView}
                  onClick={() => setChosenMap('workflow')}
                  className={mapTabClass(isWorkflowView)}
                >
                  Workflow 3D
                </button>
              </div>
              <span role="status" className="text-xs font-medium tabular-nums text-[var(--ls-muted)]">
                {visible.length} shown
              </span>
            </div>
          </section>

          <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_320px]">
            <div className="min-w-0 space-y-3">
              <div
                ref={frame}
                className={
                  fullscreen
                    ? 'fixed inset-0 z-50 h-screen w-screen bg-[var(--ls-canvas)]'
                    : 'h-[min(74vh,700px)] min-h-[440px]'
                }
              >
                {isWorkflowView ? (
                  <div className="flex h-full min-h-0 flex-col gap-2">
                    <label className="flex shrink-0 flex-wrap items-center gap-2 px-2 pt-2 text-xs text-[var(--ls-ink)]">
                      Grievance
                      <select
                        className="min-w-0 max-w-full rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2 py-1.5"
                        value={chosen?.grievance_id ?? ''}
                        onChange={(e) => {
                          if (e.target.value) showCase(e.target.value)
                          else clear()
                        }}
                      >
                        <option value="">{selected && !chosen ? `Following live: ${selected.tracking_ref}` : 'Follow live activity'}</option>
                        {cases.map((item) => (
                          <option key={item.grievance_id} value={item.grievance_id}>{item.tracking_ref}: {item.title}</option>
                        ))}
                      </select>
                    </label>
                    <div className="min-h-0 flex-1">
                      <Suspense fallback={<div role="status" className="p-4 text-sm">Loading workflow…</div>}>
                        <AgenticDigitalTwin3D
                          stationStates={states}
                          caseId={selected?.grievance_id ?? null}
                          liveEvents={selectedLiveEvents}
                          replaying={replaying}
                          selectedStationId={stage ?? liveStage}
                          onSelectStation={pickStage}
                          hasRejection={showReassignment}
                          nextAction={selected && !replaying ? nextStep(selected, caseWorkflow) : null}
                          reducedMotion={!motion}
                          isFullscreen={fullscreen}
                          onToggleFullscreen={toggleFullscreen}
                        />
                      </Suspense>
                    </div>
                  </div>
                ) : isDistrictMap ? (
                  <NandedTalukaMap
                    key={isHotspotMap ? 'hotspot' : 'pins'}
                    mode={isHotspotMap ? 'hotspot' : 'pins'}
                    cases={visible}
                    located={located}
                    locating={locating}
                    selectedId={selectedId}
                    fullscreen={fullscreen}
                    onToggleFullscreen={toggleFullscreen}
                    onSelectCase={(id) => pick({ kind: 'grievance', id })}
                  />
                ) : (
                  <CivicCity
                    key={map.id}
                    ref={city}
                    map={map}
                    cases={visible}
                    all={cases}
                    located={located}
                    cityOnly={cityOnly}
                    onCityOnly={setCityOnly}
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
                    banner={replaying ? 'Replay mode · not live' : null}
                  />
                )}
              </div>
              <Panel title={selected ? `Lifecycle · ${selected.tracking_ref}` : 'Lifecycle & replay'} note={selected ? undefined : 'Select a grievance for its 9 stages.'}>
                {selected ? <LifecycleBar states={states} selected={stage ?? liveStage} onSelect={pickStage} /> : null}
                <div className={selected ? 'mt-3 border-t border-[var(--ls-divider)] pt-3' : ''}>
                  <ReplayBar events={history} replay={replay} scope={scopeName} incomplete={Boolean(selected ? !execution || execution.history_truncated || execution.unavailable_sources.length : feed.events.length)} />
                </div>
              </Panel>
              <Panel title={selected ? `Activity · ${selected.tracking_ref}` : 'Recent activity'} note={replaying ? 'Up to replay position.' : undefined}>
                {played.length ? (
                  <ul className="max-h-72 divide-y divide-[var(--ls-divider)] overflow-y-auto rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)]">
                    {played.slice(-40).reverse().map((e, i) => <EventRow key={e.event_id} event={e} current={replaying && i === 0} onSelectCase={selected ? undefined : (id) => pick({ kind: 'grievance', id })} />)}
                  </ul>
                ) : <Empty>{feed.lastSyncedAt ? 'No events recorded.' : 'Waiting for sync.'}</Empty>}
              </Panel>
            </div>
            <aside aria-label="Operational details" className="min-w-0 space-y-3">
              <section
                aria-label="Sync and key figures"
                className="space-y-2.5 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5 text-xs text-[var(--ls-muted)]">
                    {paused ? (
                      <span className="inline-flex items-center rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-[11px] font-semibold text-[var(--ls-ink)]">
                        Paused
                      </span>
                    ) : (
                      <SyncBadge status={feed.status} />
                    )}
                    <span className="truncate whitespace-nowrap text-[11px]">
                      {feed.lastSyncedAt ? (
                        <Age at={new Date(feed.lastSyncedAt).toISOString()} />
                      ) : (
                        'Not synced'
                      )}
                    </span>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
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
                </div>
                {headline.length > 0 ? (
                  <dl className="grid grid-cols-3 gap-1.5 border-t border-[var(--ls-divider)] pt-2.5">
                    {headline.map((m) => (
                      <div
                        key={m.key}
                        title={`${m.label} — Source: ${m.source} (${m.status})`}
                        className="rounded-md bg-[var(--ls-canvas)] px-2 py-1.5"
                      >
                        <dt className="truncate text-[10px] text-[var(--ls-muted)]">
                          {shortMetricLabel(m.label)}
                        </dt>
                        <dd className="text-sm font-semibold tabular-nums text-[var(--ls-ink)]">
                          {m.value ?? '—'}
                        </dd>
                      </div>
                    ))}
                  </dl>
                ) : null}
              </section>

              {group ? (
                <GroupInspector cases={cases.filter((c) => group.includes(c.grievance_id))} onOpen={showCase} onRemove={(id) => setGroup(group.filter((x) => x !== id))} onClose={clear} />
              ) : chosen ? (
                <GrievanceInspector key={chosen.grievance_id} record={chosen} stage={liveStage} execution={execution} executionError={executionError} incidents={caseIncidents} linked={linked} onShowLinked={() => select(linked.map((c) => c.grievance_id))} replaying={replaying} onClose={clear} />
              ) : selection && selection.kind !== 'grievance' ? (
                <ObjectInspector pick={selection} cases={cases} placed={placeCases(cases, map, located).placed} incidents={incidents} overview={feed.overview} onSelectCase={(id) => pick({ kind: 'grievance', id })} onClose={clear} />
              ) : (
                <div className="space-y-3">
                  <Panel title="Needs attention" note={`${attention.length} need review or approval.`}>
                    {attention.length ? <CaseList cases={attention.slice(0, 40)} onSelect={(id) => pick({ kind: 'grievance', id })} /> : <Empty>{feed.city ? 'All clear.' : 'Not loaded.'}</Empty>}
                  </Panel>
                  <ElsewherePanel cases={visible.filter((c) => !nearby[MAPS.indexOf(map)].includes(c))} map={map} located={located} onSelect={(id) => pick({ kind: 'grievance', id })} />
                </div>
              )}
            </aside>
          </div>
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
