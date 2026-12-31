import React, { useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react'
import { CityMap2D } from './CityMap2D'
import type { CityMap } from './cityMap'
import type { CityEngine, CityLayers, Pick } from './cityEngine'
import { NONE_LOCATED, type LocatedCases } from './caseLocations'
import {
  confirmedIncident, INFRA_COLORS, INFRA_LABELS, infraFor, nearbyCases, OPERATIONAL_LABELS, operationalState, placeCases, placeDepartments, shortArea, standApart, visualFor, worstPriority, type PlacedCase,
  type Marker, type InfraKind, type OperationalState,
} from './cityModel'
import { PRIORITY_COLORS } from './format'
import type { CityCase, OperationsEvent } from './operationsApi'
import { SmallButton } from './parts'

export interface CityHandle { play(event: OperationsEvent): void; focusCase(id: string): void }

interface Props {
  map: CityMap
  /** The cases to show. */
  cases: CityCase[]
  /** Approximate places of the cases that have only a written address. */
  located?: LocatedCases
  /** Show the 3D city alone, without the street map and the issues around it. */
  cityOnly?: boolean
  onCityOnly?: (on: boolean) => void
  /** Every loaded case. It decides the places, so a filter never moves an area or a department. */
  all?: CityCase[]
  crews: Set<string>
  selectedId: string | null
  motion: boolean
  onMotionChange: (on: boolean) => void
  fullscreen: boolean
  onToggleFullscreen: () => void
  /** Several cases selected together, or null when one is selected at a time. */
  group?: string[] | null
  onGroup?: (ids: string[] | null) => void
  /** `add` is set when the person holds Shift or Ctrl. */
  onPick: (pick: Pick, add?: boolean) => void
  onClearSelection: () => void
  /** Shown when the picture is history or simulated, so it cannot be mistaken for live. */
  banner?: string | null
  ref?: React.Ref<CityHandle>
}

const ICONS: Record<InfraKind, string> = {
  water: 'M12 3c3 4 6 7.2 6 10.6A6 6 0 0 1 6 13.6C6 10.2 9 7 12 3Z',
  road: 'M9 4 5 20M15 4l4 16M12 5v3M12 11v3M12 17v3',
  streetlight: 'M7 21V7a4 4 0 0 1 8 0v1M11 8h8l-1.5 3h-5L11 8Z',
  drainage: 'M4 8h16M4 12h16M4 16h16M7 5v14M12 5v14M17 5v14',
  sanitation: 'M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13M10.5 11v5M13.5 11v5',
  environment: 'M12 21v-7M12 14c-5 0-6-3-6-5s2-6 6-6 6 4 6 6-1 5-6 5Z',
  animal: 'M12 12c-3 0-5 2.5-5 5 0 2 2 2.5 5 2.5s5-.5 5-2.5c0-2.5-2-5-5-5ZM6 9.5v1M10 5.5v1.5M14 5.5v1.5M18 9.5v1',
  facility: 'M4 20h16M5 20V10l7-5 7 5v10M10 20v-5h4v5',
}
const STATE_MARK: Partial<Record<OperationalState, string>> = {
  delayed: '!', pending_verification: '?', pending_approval: '?', working: '▶', closed: '✓',
}

const LAYERS: [keyof CityLayers, string][] = [
  ['routes', 'Routes'], ['communications', 'Communications'], ['underground', 'Pipes and drains'], ['power', 'Power lines'], ['labels', 'Labels'],
]
const KEYS: Record<string, Parameters<CityEngine['nudge']>[0]> = {
  ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down', '+': 'in', '=': 'in', '-': 'out', q: 'turn-left', e: 'turn-right',
}

function hasWebGL() {
  try {
    return Boolean(document.createElement('canvas').getContext('webgl2'))
  } catch {
    return false
  }
}

/** Pins at one spot stand this far apart on the screen, but never further than MAX_GAP metres on the ground. */
const PIN_GAP = 46
const MAX_GAP = 260

export const CivicCity: React.FC<Props> = ({
  map: area, cases, all = cases, located = NONE_LOCATED, cityOnly = false, onCityOnly, crews, selectedId, motion, fullscreen, onToggleFullscreen, group = null, onGroup, onPick, onClearSelection, banner, ref,
}) => {
  const [webgl, setWebgl] = useState(hasWebGL)
  const [mode, setMode] = useState<'3d' | '2d'>(() => (webgl ? '3d' : '2d'))
  const [ready, setReady] = useState(false)
  const [layers, setLayers] = useState<CityLayers>({ routes: true, communications: false, underground: false, power: false, labels: true })
  const [hidden, setHidden] = useState<InfraKind[]>([])
  const [layersOpen, setLayersOpen] = useState(false)
  const [clusters, setClusters] = useState<Marker[]>([])
  const [openCluster, setOpenCluster] = useState<string[] | null>(null)
  const [engineReady, setEngineReady] = useState(0)
  const [recent, setRecent] = useState<{ text: string; replayed: boolean } | null>(null)
  const replayed = Boolean(banner)

  const mount = useRef<HTMLDivElement | null>(null)
  const engine = useRef<CityEngine | null>(null)
  const pins = useRef(new Map<string, HTMLElement>())
  const signature = useRef('')

  const map = useMemo(() => ({ ...placeCases(all, area, located), nearby: nearbyCases(all, area, located), departments: placeDepartments(all, area) }), [all, area, located])
  const everyCase = useMemo(() => { const ids = new Set(cases.map((c) => c.grievance_id)); return [...map.placed, ...map.nearby].filter((p) => ids.has(p.record.grievance_id)) }, [map, cases])
  const districts = useMemo(() => { const labels = new Set(everyCase.map((p) => p.record.area_label && shortArea(p.record.area_label))); return map.districts.filter((d) => labels.has(d.label)) }, [map, everyCase])
  // Places are fixed before a layer is hidden, so the rest does not move. The selection stays visible.
  const placed = useMemo(
    () => everyCase.filter((p) => !(cityOnly && p.away) && (!hidden.includes(p.infra) || p.record.grievance_id === selectedId)),
    [everyCase, hidden, selectedId, cityOnly],
  )
  const hiddenByLayers = everyCase.filter((p) => !(cityOnly && p.away)).length - placed.length
  const around = everyCase.filter((p) => p.away).length
  const present = useMemo(() => [...new Set(cases.map((c) => infraFor(c.category_name)))], [cases])
  const departments = useMemo(() => { const ids = new Set(cases.map((c) => c.department_id)); return map.departments.filter((d) => ids.has(d.id)) }, [map, cases])
  const byId = useMemo(() => new Map(placed.map((p) => [p.record.grievance_id, p])), [placed])
  // An issue that arrives at the place of an open list joins the list.
  const opened = (openCluster ?? []).flatMap((id) => byId.get(id) ?? [])
  const listed = placed.filter((p) => opened.some((o) => o === p || (o.x === p.x && o.z === p.z && o.infra === p.infra)))

  const latest = useRef({ placed, districts, departments, selectedId, onPick, motion })
  useEffect(() => {
    latest.current = { placed, districts, departments, selectedId, onPick, motion }
    engine.current?.refreshLabels()
  })

  useEffect(() => {
    if (mode !== '3d' || !mount.current) return
    const host = mount.current
    let cancelled = false
    let created: CityEngine | null = null
    const fail = () => { if (!cancelled) { setWebgl(false); setMode('2d') } }
    void import('./cityEngine').then(({ createCityEngine }) => {
      if (cancelled) return
      created = createCityEngine(host, {
        map: area,
        motion: latest.current.motion,
        onPick: (pick) => latest.current.onPick(pick),
        onReady: () => { if (!cancelled) setReady(true) },
        onLost: fail,
        onFrame: (project) => {
          const now = latest.current
          const inView = now.placed.flatMap((p) => {
            const at = project(p.x, 0, p.z)
            if (!at.visible) return []
            const [east, south] = [project(p.x + 10, 0, p.z), project(p.x, 0, p.z + 10)]
            const pixelsPerMetre = Math.max(Math.hypot(east.x - at.x, east.y - at.y), Math.hypot(south.x - at.x, south.y - at.y)) / 10
            return [{ p, gap: Math.min(PIN_GAP / pixelsPerMetre, MAX_GAP) }]
          })
          const next = standApart(inView, now.selectedId)
          const key = next.map((c) => c.ids.join('+')).join()
          if (key !== signature.current) { signature.current = key; setClusters(next) }
          const move = (id: string, at: { x: number; y: number; visible: boolean }) => {
            const el = pins.current.get(id)
            if (!el) return
            el.style.transform = `translate(${at.x.toFixed(1)}px, ${at.y.toFixed(1)}px)`
            el.style.visibility = at.visible ? 'visible' : 'hidden'
          }
          for (const c of next) {
            const at = project(c.x, 0, c.z)
            move(c.key, at)
            // A pin in front covers the one behind it.
            const el = pins.current.get(c.key)
            if (el) el.style.zIndex = c.key === now.selectedId ? '9999' : String(Math.max(1, Math.round(at.y)))
          }
          for (const d of now.departments) move(`d:${d.id}`, project(d.x, 2, d.z))
          for (const d of now.districts) move(`a:${d.label}`, project(d.x, 1, d.z + 14))
          for (const l of area.labels) move(`l:${l.name}`, project(l.x, 16, l.z))
        },
      })
      engine.current = created
      setEngineReady((n) => n + 1)
    }).catch(fail)
    return () => {
      cancelled = true
      created?.dispose()
      engine.current = null
      signature.current = ''
      setReady(false)
      setClusters([])
    }
  }, [mode, area])

  useEffect(() => {
    // Only issues on the model itself get a street, a crew and a site.
    engine.current?.update({ placed: placed.filter((p) => !p.away), outside: placed.filter((p) => p.away), departments, crews, selectedId, layers })
  }, [placed, departments, crews, selectedId, layers, engineReady])
  useEffect(() => { engine.current?.setMotion(motion) }, [motion])
  // Labels that React has just added need one more frame to be positioned.
  useEffect(() => { engine.current?.refreshLabels() }, [clusters, layers.labels])

  // The camera follows a new selection, not every data refresh.
  const flown = useRef<string | null>(null)
  useEffect(() => {
    if (!ready || flown.current === selectedId) return
    const before = flown.current
    flown.current = selectedId
    const p = selectedId ? byId.get(selectedId) : undefined
    if (p) engine.current?.focus([p])
    else if (before) engine.current?.reset()
  }, [selectedId, ready, byId])

  useImperativeHandle(ref, () => ({
    play(event) {
      const visual = visualFor(event)
      if (!visual || !event.grievance_id) return
      engine.current?.play(event.grievance_id, visual)
      setRecent({ text: `${visual.label}: ${event.tracking_ref ?? 'grievance'}`, replayed })
    },
    focusCase(id) {
      const p = byId.get(id)
      if (p) engine.current?.focus([p])
    },
  }), [byId, replayed])

  const pin = useCallback((id: string) => (el: HTMLElement | null) => {
    if (el) pins.current.set(id, el)
    else pins.current.delete(id)
  }, [])

  const reset = () => { onClearSelection(); setOpenCluster(null); engine.current?.reset() }
  const onKey = (e: React.KeyboardEvent) => {
    if ((e.target as HTMLElement).closest('button, input, select') && !e.key.startsWith('Arrow')) return
    if (e.key === 'Escape' && openCluster) { setOpenCluster(null); return }
    if (mode !== '3d') return
    if (KEYS[e.key]) { e.preventDefault(); engine.current?.nudge(KEYS[e.key]) }
    if (e.key === '0') reset()
  }
  /** One issue, or several of one kind at one place under a number. */
  const issuePin = (p: PlacedCase, ids: string[]) => {
    const id = p.record.grievance_id
    const members = ids.flatMap((one) => byId.get(one) ?? [])
    const many = members.length > 1
    const chosen = id === selectedId || Boolean(group && ids.some((one) => group.includes(one)))
    const state = operationalState(p.record)
    const worst = many ? worstPriority(members) : p.record.priority
    const color = PRIORITY_COLORS[worst] ?? '#526f8c'
    const approximate = members.every((m) => m.approximate)
    const disc = approximate ? { borderColor: color } : { background: color }
    const size = chosen ? 'h-10 w-10' : many ? 'h-9 w-9' : 'h-7 w-7'
    const about = `${INFRA_LABELS[p.infra]}${approximate ? ', approximate place from the written address' : ''}`
    return (
      <button
        type="button"
        onClick={(e) => (many ? setOpenCluster(ids) : onPick({ kind: 'grievance', id }, e.shiftKey || e.ctrlKey || e.metaKey))}
        aria-pressed={chosen}
        aria-label={many ? `${members.length} similar grievances, ${about}, highest priority ${worst.toLowerCase()}` : `${p.record.tracking_ref}, ${worst.toLowerCase()} priority, ${OPERATIONAL_LABELS[state]}, ${about}`}
        title={many ? `${members.length} similar grievances here. Click to list them.` : `${p.record.tracking_ref} · ${OPERATIONAL_LABELS[state]}${approximate ? ' · approximate, from the written address' : ''}`}
        className="pointer-events-auto relative block -translate-x-1/2 -translate-y-full"
      >
        {many ? <span aria-hidden="true" style={disc} className={`absolute -left-1.5 -top-1 rounded-full border-2 opacity-70 shadow ${approximate ? 'border-dashed bg-white' : 'border-white'} ${size}`} /> : null}
        <span
          style={disc}
          className={`relative flex items-center justify-center rounded-full border-2 shadow-md ${approximate ? 'border-dashed bg-white' : 'border-white'} ${size} ${chosen ? 'ring-2 ring-[#1d5b79]' : ''}`}
        >
          <svg viewBox="0 0 24 24" className={chosen || many ? 'h-5 w-5' : 'h-4 w-4'} fill="none" stroke={approximate ? color : '#fff'} strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d={ICONS[p.infra]} />
          </svg>
        </span>
        {id === selectedId ? (
          <span className="absolute bottom-full left-1/2 mb-1.5 line-clamp-2 w-max max-w-56 -translate-x-1/2 rounded-md border border-[#7fa2c2] bg-white px-2 py-1 text-center text-xs font-semibold leading-tight text-[#12263a] shadow-md">
            {p.record.title}
          </span>
        ) : null}
        <span aria-hidden="true" className="mx-auto block h-2 w-0.5 bg-white shadow" />
        {many ? (
          <span aria-hidden="true" className="absolute -right-2 -top-2 flex h-5 min-w-5 items-center justify-center rounded-full border-2 border-white bg-[#12263a] px-1 text-[11px] font-bold leading-none tabular-nums text-white shadow">
            {members.length}
          </span>
        ) : STATE_MARK[state] ? (
          <span aria-hidden="true" className="absolute -right-1.5 -top-1.5 flex h-4 w-4 items-center justify-center rounded-full border border-[#7fa2c2] bg-white text-[9px] font-bold text-[#12263a]">
            {STATE_MARK[state]}
          </span>
        ) : null}
      </button>
    )
  }

  // A label from the replay must not stay on screen as if it were live.
  const shown = recent?.replayed === replayed ? recent.text : null
  const pinBase = 'absolute left-0 top-0 will-change-transform'
  return (
    <div
      className={`relative h-full min-h-[420px] w-full overflow-hidden bg-[#dcecf8] ${
        fullscreen
          ? 'rounded-none border-0'
          : 'rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)]'
      }`}
      role="region"
      aria-label="Civic operations city"
      onKeyDown={onKey}
    >
      {mode === '2d' ? (
        <CityMap2D map={area} placed={placed} districts={districts} departments={departments} selectedId={selectedId} group={group ?? []} onPick={onPick} onOpen={setOpenCluster} />
      ) : (
        <div
          ref={mount}
          tabIndex={0}
          role="application"
          aria-label="3D city. Arrow keys move, plus and minus zoom, Q and E turn, 0 resets. Use Tab to reach each grievance."
          className="absolute inset-0 outline-offset-[-3px] focus-visible:outline-2 focus-visible:outline-[var(--ls-focus-ring)]"
        >
          <div className="pointer-events-none absolute inset-0 isolate overflow-hidden">
            {layers.labels ? districts.map((d) => (
              <span key={d.label} ref={pin(`a:${d.label}`)} className={pinBase}>
                <span className="block max-w-40 -translate-x-1/2 truncate rounded bg-white/75 px-1.5 py-0.5 text-[10px] font-medium text-[#2e4a66]">{d.label}</span>
              </span>
            )) : null}
            {layers.labels ? area.labels.map((l) => (
              <span key={l.name} ref={pin(`l:${l.name}`)} className={pinBase}>
                <span className="block max-w-44 -translate-x-1/2 -translate-y-full rounded border border-[#d8b866] bg-[#fff8e3]/95 px-1.5 py-0.5 text-center text-[11px] font-semibold leading-tight text-[#5b4408]">{l.name}</span>
              </span>
            )) : null}
            {layers.labels ? departments.map((d) => (
              <span key={d.id} ref={pin(`d:${d.id}`)} className={pinBase}>
                <button
                  type="button"
                  onClick={() => onPick({ kind: 'department', id: d.id })}
                  className="pointer-events-auto block -translate-x-1/2 -translate-y-full whitespace-nowrap rounded-md border border-[#7fa2c2] bg-white/95 px-2 py-1 text-[11px] font-semibold text-[#12263a] shadow-sm hover:bg-[#dbeaf8]"
                >
                  {d.name}
                </button>
              </span>
            )) : null}
            {clusters.map((c) => {
              const p = byId.get(c.key)
              if (!p) return null
              const members = c.ids.flatMap((id) => byId.get(id) ?? [])
              if (confirmedIncident(members.map((m) => m.record))) {
                const worst = worstPriority(members)
                return (
                  <span key={c.key} ref={pin(c.key)} className={pinBase}>
                    <button
                      type="button"
                      onClick={() => setOpenCluster(c.ids)}
                      aria-label={`One confirmed incident with ${c.ids.length} grievances, highest priority ${worst.toLowerCase()}`}
                      title="One confirmed incident"
                      style={{ borderColor: PRIORITY_COLORS[worst] }}
                      className="pointer-events-auto flex h-10 w-10 -translate-x-1/2 -translate-y-1/2 items-center justify-center border-[3px] text-sm font-bold shadow-md hover:scale-105 rounded-lg bg-[#7a2e8e] text-white"
                    >
                      {c.ids.length}
                    </button>
                  </span>
                )
              }
              return (
                <span key={c.key} ref={pin(c.key)} className={pinBase}>
                  {issuePin(p, c.ids)}
                </span>
              )
            })}
          </div>
          {!ready ? (
            <div role="status" className="absolute inset-0 flex items-center justify-center bg-[#dcecf8] text-sm font-medium text-[var(--ls-brand)]">Loading the city…</div>
          ) : null}
        </div>
      )}

      <div className="absolute left-3 top-3 z-[25] flex max-w-[calc(100%-1.5rem)] flex-wrap items-center gap-1 rounded-lg border border-white/70 bg-white/80 p-1 shadow-xs backdrop-blur-sm">
        <SmallButton pressed={layersOpen} aria-expanded={layersOpen} onClick={() => setLayersOpen((v) => !v)}>Layers</SmallButton>
        {onGroup ? <SmallButton pressed={Boolean(group)} title="Hold Shift or Ctrl while clicking pins" onClick={() => onGroup(group ? null : selectedId ? [selectedId] : [])}>Select several</SmallButton> : null}
        <SmallButton onClick={reset}>Reset view</SmallButton>
        {around && onCityOnly ? <SmallButton onClick={() => onCityOnly(!cityOnly)}>{cityOnly ? `Show issues around (${around})` : 'Focus 3D city'}</SmallButton> : null}
        <SmallButton disabled={!webgl} title={webgl ? undefined : '3D is not available in this browser'} onClick={() => setMode((m) => (m === '3d' ? '2d' : '3d'))}>{mode === '3d' ? '2D view' : '3D view'}</SmallButton>
        <SmallButton onClick={onToggleFullscreen}>{fullscreen ? 'Exit' : 'Fullscreen'}</SmallButton>
      </div>

      {layersOpen ? (
        <fieldset className="absolute left-3 top-14 z-30 max-h-[70%] space-y-1.5 overflow-y-auto rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs shadow-md">
          <legend className="sr-only">Map layers</legend>
          {mode === '3d' ? LAYERS.map(([key, label]) => (
            <label key={key} className="flex items-center gap-2 text-[var(--ls-ink)]">
              <input type="checkbox" checked={layers[key]} onChange={(e) => setLayers((l) => ({ ...l, [key]: e.target.checked }))} />
              {label}
            </label>
          )) : null}
          {present.length ? <p className="pt-1 font-semibold text-[var(--ls-ink)]">Grievance types</p> : null}
          {(Object.keys(INFRA_LABELS) as InfraKind[]).filter((k) => present.includes(k)).map((k) => (
            <label key={k} className="flex items-center gap-2 text-[var(--ls-ink)]">
              <input type="checkbox" checked={!hidden.includes(k)} onChange={(e) => setHidden((h) => (e.target.checked ? h.filter((x) => x !== k) : [...h, k]))} />
              <span aria-hidden="true" className="h-2.5 w-2.5 rounded-full" style={{ background: INFRA_COLORS[k] }} />{INFRA_LABELS[k]}
            </label>
          ))}
        </fieldset>
      ) : null}

      {listed.length ? (
        <div role="dialog" aria-label="Grievances at this place" className="absolute right-3 top-14 z-30 w-64 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 shadow-md">
          <div className="mb-2 flex items-center justify-between text-xs font-semibold text-[var(--ls-ink)]">
            {confirmedIncident(listed.map((p) => p.record)) ? `One incident, ${listed.length} grievances` : `${listed.length} similar grievances`}
            <SmallButton autoFocus onClick={() => setOpenCluster(null)}>Close</SmallButton>
          </div>
          <ul className="max-h-64 space-y-1 overflow-y-auto">
            {listed.map(({ record, infra }) => {
              const id = record.grievance_id
              return (
                <li key={id}>
                  <button
                    type="button"
                    aria-pressed={id === selectedId || Boolean(group?.includes(id))}
                    className="flex w-full items-start gap-2 rounded px-2 py-1.5 text-left text-xs text-[var(--ls-ink)] hover:bg-[var(--ls-hover)] aria-pressed:bg-[var(--ls-hover)]"
                    onClick={(e) => {
                      const add = e.shiftKey || e.ctrlKey || e.metaKey
                      if (!add && !group) setOpenCluster(null)
                      onPick({ kind: 'grievance', id }, add)
                    }}
                  >
                    <span aria-hidden="true" className="mt-1 h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: PRIORITY_COLORS[record.priority] }} />
                    <span className="min-w-0">
                      <span className="block truncate font-semibold">{record.title}</span>
                      <span className="block text-[var(--ls-ink-secondary)]">{record.tracking_ref} · {record.priority.toLowerCase()} · {OPERATIONAL_LABELS[operationalState(record)]}</span>
                      <span className="sr-only">{INFRA_LABELS[infra]}</span>
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        </div>
      ) : null}

      {banner ? (
        <p className="absolute left-1/2 top-14 z-20 -translate-x-1/2 rounded-full border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3 py-1 text-xs font-semibold text-[var(--ls-state-warning-fg)]">{banner}</p>
      ) : null}
      <div className="pointer-events-none absolute bottom-3 left-3 z-[25] max-w-[min(65%,36rem)] space-y-1.5">
        <p role="status" className={shown ? 'inline-block rounded-md bg-white/95 px-2.5 py-1 text-xs font-semibold text-[#12263a] shadow-sm' : 'sr-only'}>{shown ? `${replayed ? 'Replayed' : 'Live'}: ${shown}` : ''}</p>
        <p className="pointer-events-auto rounded-md border border-white/70 bg-white/85 px-2.5 py-1 text-[11px] text-[#2e4a66] backdrop-blur-sm">
          {hiddenByLayers ? `${hiddenByLayers} hidden by layers · ` : ''}{area.name} · Solid pin = exact place that the citizen confirmed, dashed = from the written address, number = similar grievances at one place (scenery illustrative) ·{' '}
          <a href={`${import.meta.env.BASE_URL}city/${area.id}-CREDITS.txt`} target="_blank" rel="noreferrer" className="underline">
            © OpenStreetMap, Overture Maps · Mini Skyline
          </a>
        </p>
      </div>
      <ul aria-label="Marker icons" className="pointer-events-none absolute bottom-3 right-3 z-[25] hidden items-center gap-2.5 rounded-md border border-white/70 bg-white/85 px-2.5 py-1 text-[11px] text-[#2e4a66] backdrop-blur-sm 2xl:flex">
        {(['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'] as const).map((level) => (
          <li key={level} className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-full" style={{ background: PRIORITY_COLORS[level] }} />{level.charAt(0) + level.slice(1).toLowerCase()}</li>
        ))}
        <li className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-sm bg-[#7a2e8e]" />Incident</li>
      </ul>
    </div>
  )
}

