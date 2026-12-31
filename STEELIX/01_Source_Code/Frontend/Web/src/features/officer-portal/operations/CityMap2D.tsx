import React, { useMemo, useState } from 'react'
import {
  confirmedIncident, INFRA_COLORS, INFRA_LABELS, standApart, worstPriority,
  type District, type InfraKind, type PlacedCase, type PlacedDepartment,
} from './cityModel'
import type { CityMap, Point } from './cityMap'
import { surroundings } from './surroundings'
import type { Pick } from './cityEngine'
import { SmallButton } from './parts'
import { PRIORITY_COLORS } from './format'

interface Props {
  map: CityMap
  placed: PlacedCase[]
  districts: District[]
  departments: PlacedDepartment[]
  selectedId: string | null
  group: string[]
  onPick: (pick: Pick, add?: boolean) => void
  /** Lists the issues that share one marker. */
  onOpen: (ids: string[]) => void
}

const outline = (rings: Point[][]) => rings.map((r) => `M${r.map((p) => `${p.x} ${p.z}`).join('L')}Z`).join('')
/** The same city and records without WebGL. */
export const CityMap2D: React.FC<Props> = ({ map, placed, districts, departments, selectedId, group, onPick, onOpen }) => {
  const outside = useMemo(() => placed.filter((p) => p.away), [placed])
  const tiles = useMemo(() => surroundings(map, outside), [map, outside])
  const size = Math.max(map.half.x + 6, map.half.z + 6, ...outside.map((p) => Math.max(Math.abs(p.x), Math.abs(p.z)) * 1.35)) * 2
  const FULL = { x: -size / 2, z: -size / 2, size }
  // Until someone zooms or moves, the whole map is shown, also when more issues arrive.
  const [moved, setView] = useState<typeof FULL | null>(null)
  const view = moved ?? FULL
  const drawing = useMemo(() => ({
    houses: map.buildings.map((b) => outline(b.rings)).join(''),
    streets: map.roads.map((r) => ({ id: r.id, w: r.w, line: r.points.map((p) => `${p.x},${p.z}`).join(' ') })),
    land: ([['dry', '#ddcba6'], ['farm', '#e3d58b'], ['shrub', '#c3d295'], ['forest', '#a5c98f']] as const).map(([kind, fill]) => ({ kind, fill, d: outline(map.land[kind]) })),
  }), [map])
  const unit = view.size / 100
  const markers = useMemo(
    () => standApart(placed.map((p) => ({ p, gap: unit * 3.1 })), selectedId),
    [placed, unit, selectedId],
  )
  const byId = useMemo(() => new Map(placed.map((p) => [p.record.grievance_id, p])), [placed])
  const selected = selectedId ? byId.get(selectedId) : undefined

  const zoom = (factor: number, at?: { x: number; z: number }) => setView((was) => {
    const v = was ?? FULL
    const size = Math.min(FULL.size, Math.max(90, v.size * factor))
    const cx = at?.x ?? v.x + v.size / 2
    const cz = at?.z ?? v.z + v.size / 2
    return { x: cx - size / 2, z: cz - size / 2, size }
  })
  const pan = (dx: number, dz: number) => setView({ ...view, x: view.x + dx * view.size * 0.2, z: view.z + dz * view.size * 0.2 })
  const onKey = (e: React.KeyboardEvent) => {
    const act: Record<string, () => void> = {
      ArrowLeft: () => pan(-1, 0), ArrowRight: () => pan(1, 0), ArrowUp: () => pan(0, -1), ArrowDown: () => pan(0, 1),
      '+': () => zoom(0.7), '=': () => zoom(0.7), '-': () => zoom(1.4), '0': () => setView(null),
    }
    if (act[e.key]) { e.preventDefault(); act[e.key]() }
  }
  const press = (action: (add: boolean) => void) => ({
    onClick: (e: React.MouseEvent) => action(e.shiftKey || e.ctrlKey || e.metaKey),
    onKeyDown: (e: React.KeyboardEvent) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); action(e.shiftKey || e.ctrlKey || e.metaKey) } },
    role: 'button' as const, tabIndex: 0, style: { cursor: 'pointer' },
  })

  const issuePin = (p: PlacedCase, at: Point) => {
    const id = p.record.grievance_id
    const label = `${p.record.tracking_ref}, ${p.record.priority} priority, ${INFRA_LABELS[p.infra as InfraKind]}${p.approximate ? ', approximate place from the written address' : ''}`
    const color = PRIORITY_COLORS[p.record.priority] ?? '#526f8c'
    const inGroup = group.includes(id)
    return (
      <g key={id} {...press((add) => onPick({ kind: 'grievance', id: p.record.grievance_id }, add))} aria-label={label} aria-pressed={id === selectedId || group.includes(id)}>
        <title>{label}</title>
        <circle cx={at.x} cy={at.z} r={unit * (id === selectedId ? 2 : 1.4)} fill={p.approximate ? '#fff' : color} stroke={inGroup ? '#12263a' : p.approximate ? color : '#fff'} strokeWidth={unit * (inGroup ? 0.6 : 0.35)} strokeDasharray={p.approximate ? `${unit * 0.7} ${unit * 0.45}` : undefined} />
      </g>
    )
  }

  return (
    <div className="absolute inset-0 bg-[var(--ls-surface-subtle)] pt-14">
      <svg
        viewBox={`${view.x} ${view.z} ${view.size} ${view.size}`}
        className="h-full w-full"
        role="group"
        aria-label="2D map of the city. Use the arrow keys to move, plus and minus to zoom, 0 to reset."
        tabIndex={0}
        onKeyDown={onKey}
      >
        {tiles.map((t) => <image key={t.url} href={t.url} x={t.x - t.width / 2} y={t.z - t.depth / 2} width={t.width} height={t.depth} preserveAspectRatio="none" />)}
        <rect x={-map.half.x} y={-map.half.z} width={map.half.x * 2} height={map.half.z * 2} fill="#efe8d8" />
        {drawing.land.map((l) => <path key={l.kind} d={l.d} fill={l.fill} fillRule="evenodd" />)}
        <path d={outline(map.water)} fill="#7db8d8" />
        <g fill="none" stroke="#a9b3bd" strokeLinecap="round" strokeLinejoin="round">
          {drawing.streets.map((r) => <polyline key={r.id} points={r.line} strokeWidth={r.w} />)}
        </g>
        <path d={drawing.houses} fill="#e3c6a4" stroke="#b6906a" strokeWidth={0.4} fillRule="evenodd" />
        <path d={outline(map.enclosure)} fill="#f6edd6" stroke="#c79a2e" strokeWidth={1} fillRule="evenodd" />
        {map.labels.map((l) => (
          <g key={l.name}>
            <circle cx={l.x} cy={l.z} r={unit * 0.5} fill="#7a5a10" />
            <text x={l.x} y={l.z - unit} textAnchor="middle" fontSize={Math.min(FULL.size * 0.015, unit * 1.6)} fontWeight={600} fill="#5b4408" stroke="#fff" strokeWidth={unit * 0.35} paintOrder="stroke">{l.name}</text>
          </g>
        ))}
        {districts.map((d) => (
          <text key={d.label} x={d.x} y={d.z} textAnchor="middle" fontSize={Math.min(FULL.size * 0.0165, unit * 1.9)} fontWeight={600} fill="#2e4a66" stroke="#fff" strokeWidth={unit * 0.35} paintOrder="stroke">{d.label}</text>
        ))}
        {selected ? <circle cx={selected.x} cy={selected.z} r={unit * 4} fill={INFRA_COLORS[selected.infra]} opacity={0.22} /> : null}
        {departments.map((d) => (
          <g key={d.id} {...press(() => onPick({ kind: 'department', id: d.id }))} aria-label={`Department: ${d.name}`}>
            <rect x={d.x - unit * 1.4} y={d.z - unit * 1.4} width={unit * 2.8} height={unit * 2.8} rx={unit * 0.4} fill="#1d5b79" />
            <text x={d.x} y={d.z + unit * 3.3} textAnchor="middle" fontSize={unit * 1.7} fontWeight={600} fill="#12263a">{d.name}</text>
          </g>
        ))}
        {markers.map((c) => {
          const p = byId.get(c.key)
          if (!p) return null
          if (c.ids.length > 1) {
            const members = c.ids.flatMap((id) => byId.get(id) ?? [])
            const one = confirmedIncident(members.map((m) => m.record))
            const worst = worstPriority(members)
            const dark = c.key === selectedId || c.ids.some((id) => group.includes(id))
            return (
              <g key={c.key} {...press(() => onOpen(c.ids))} aria-pressed={dark} aria-label={one ? `One confirmed incident with ${members.length} grievances` : `${members.length} similar grievances, ${INFRA_LABELS[p.infra]}, highest priority ${worst.toLowerCase()}`}>
                <circle cx={c.x} cy={c.z} r={unit * 2.3} fill={one ? '#7a2e8e' : PRIORITY_COLORS[worst]} stroke={dark ? '#12263a' : '#fff'} strokeWidth={unit * (dark ? 0.6 : 0.3)} />
                <text x={c.x} y={c.z + unit * 0.7} textAnchor="middle" fontSize={unit * 2} fontWeight={700} fill="#fff">{members.length}</text>
              </g>
            )
          }
          return issuePin(p, c)
        })}
      </svg>
      <div className="absolute bottom-3 right-3 flex gap-1">
        <SmallButton onClick={() => zoom(0.7)} aria-label="Zoom in">+</SmallButton>
        <SmallButton onClick={() => zoom(1.4)} aria-label="Zoom out">−</SmallButton>
        <SmallButton onClick={() => setView(null)}>Reset</SmallButton>
      </div>
    </div>
  )
}
