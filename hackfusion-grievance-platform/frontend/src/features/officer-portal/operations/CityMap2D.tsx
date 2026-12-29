import React, { useMemo, useState } from 'react'
import {
  BUILDINGS, CITY_HALF, clusterPoints, confirmedIncident, ENCLOSURE, INFRA_COLORS, INFRA_LABELS, ROADS,
  type District, type InfraKind, type PlacedCase, type PlacedDepartment, type Point,
} from './cityModel'
import type { Pick } from './cityEngine'
import { SmallButton } from './parts'
import { PRIORITY_COLORS } from './format'

interface Props {
  placed: PlacedCase[]
  districts: District[]
  departments: PlacedDepartment[]
  selectedId: string | null
  group: string[]
  onPick: (pick: Pick, add?: boolean) => void
}

const outline = (rings: Point[][]) => rings.map((r) => `M${r.map((p) => `${p.x} ${p.z}`).join('L')}Z`).join('')
const HOUSES = BUILDINGS.map((b) => outline(b.rings)).join('')
const STREETS = ROADS.map((r) => ({ id: r.id, w: r.w, line: r.points.map((p) => `${p.x},${p.z}`).join(' ') }))
const FULL = { x: -CITY_HALF - 6, z: -CITY_HALF - 6, size: CITY_HALF * 2 + 12 }

/** The same city and records without WebGL. */
export const CityMap2D: React.FC<Props> = ({ placed, districts, departments, selectedId, group, onPick }) => {
  const [view, setView] = useState(FULL)
  const unit = view.size / 100
  const clusters = useMemo(
    () => clusterPoints(placed.map((p) => ({ id: p.record.grievance_id, x: p.x, y: p.z })), unit * 4.4, selectedId),
    [placed, unit, selectedId],
  )
  const byId = useMemo(() => new Map(placed.map((p) => [p.record.grievance_id, p])), [placed])
  const selected = selectedId ? byId.get(selectedId) : undefined

  const zoom = (factor: number, at?: { x: number; z: number }) => setView((v) => {
    const size = Math.min(FULL.size, Math.max(90, v.size * factor))
    const cx = at?.x ?? v.x + v.size / 2
    const cz = at?.z ?? v.z + v.size / 2
    return { x: cx - size / 2, z: cz - size / 2, size }
  })
  const pan = (dx: number, dz: number) => setView((v) => ({ ...v, x: v.x + dx * v.size * 0.2, z: v.z + dz * v.size * 0.2 }))
  const onKey = (e: React.KeyboardEvent) => {
    const act: Record<string, () => void> = {
      ArrowLeft: () => pan(-1, 0), ArrowRight: () => pan(1, 0), ArrowUp: () => pan(0, -1), ArrowDown: () => pan(0, 1),
      '+': () => zoom(0.7), '=': () => zoom(0.7), '-': () => zoom(1.4), '0': () => setView(FULL),
    }
    if (act[e.key]) { e.preventDefault(); act[e.key]() }
  }
  const press = (action: (add: boolean) => void) => ({
    onClick: (e: React.MouseEvent) => action(e.shiftKey || e.ctrlKey || e.metaKey),
    onKeyDown: (e: React.KeyboardEvent) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); action(e.shiftKey || e.ctrlKey || e.metaKey) } },
    role: 'button' as const, tabIndex: 0, style: { cursor: 'pointer' },
  })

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
        <rect x={-CITY_HALF} y={-CITY_HALF} width={CITY_HALF * 2} height={CITY_HALF * 2} fill="#efe8d8" />
        <g fill="none" stroke="#a9b3bd" strokeLinecap="round" strokeLinejoin="round">
          {STREETS.map((r) => <polyline key={r.id} points={r.line} strokeWidth={r.w} />)}
        </g>
        <path d={HOUSES} fill="#e3c6a4" stroke="#b6906a" strokeWidth={0.4} fillRule="evenodd" />
        <path d={outline(ENCLOSURE)} fill="#f6edd6" stroke="#c79a2e" strokeWidth={1} fillRule="evenodd" />
        <circle cx={25} cy={37.4} r={8} fill="#e8b034" stroke="#fff" strokeWidth={1.4} />
        <text x={25} y={56} textAnchor="middle" fontSize={Math.min(9, unit * 1.9)} fontWeight={600} fill="#6b4c00">Hazur Sahib</text>
        {districts.map((d) => (
          <text key={d.label} x={d.x} y={d.z} textAnchor="middle" fontSize={Math.min(10, unit * 1.9)} fontWeight={600} fill="#2e4a66" stroke="#fff" strokeWidth={unit * 0.35} paintOrder="stroke">{d.label}</text>
        ))}
        {selected ? <circle cx={selected.x} cy={selected.z} r={unit * 4} fill={INFRA_COLORS[selected.infra]} opacity={0.22} /> : null}
        {departments.map((d) => (
          <g key={d.id} {...press(() => onPick({ kind: 'department', id: d.id }))} aria-label={`Department: ${d.name}`}>
            <rect x={d.x - unit * 1.4} y={d.z - unit * 1.4} width={unit * 2.8} height={unit * 2.8} rx={unit * 0.4} fill="#1d5b79" />
            <text x={d.x} y={d.z + unit * 3.3} textAnchor="middle" fontSize={unit * 1.7} fontWeight={600} fill="#12263a">{d.name}</text>
          </g>
        ))}
        {clusters.map((c) => {
          const p = byId.get(c.ids[0])
          if (!p) return null
          if (c.ids.length > 1) {
            const one = confirmedIncident(c.ids.flatMap((id) => byId.get(id)?.record ?? []))
            return (
              <g key={c.key} {...press(() => zoom(0.5, { x: c.x, z: c.y }))} aria-label={one ? `One confirmed incident with ${c.ids.length} grievances. Zoom in.` : `${c.ids.length} grievances close together. Zoom in.`}>
                <circle cx={c.x} cy={c.y} r={unit * 2.3} fill={one ? '#7a2e8e' : '#1d5b79'} stroke="#fff" strokeWidth={unit * 0.3} />
                <text x={c.x} y={c.y + unit * 0.7} textAnchor="middle" fontSize={unit * 2} fontWeight={700} fill="#fff">{c.ids.length}</text>
              </g>
            )
          }
          const label = `${p.record.tracking_ref}, ${p.record.priority} priority, ${INFRA_LABELS[p.infra as InfraKind]}`
          return (
            <g key={c.key} {...press((add) => onPick({ kind: 'grievance', id: p.record.grievance_id }, add))} aria-label={label} aria-pressed={c.key === selectedId || group.includes(c.key)}>
              <title>{label}</title>
              <circle cx={p.x} cy={p.z} r={unit * (c.key === selectedId ? 2 : 1.4)} fill={PRIORITY_COLORS[p.record.priority] ?? '#526f8c'} stroke={group.includes(c.key) ? '#12263a' : '#fff'} strokeWidth={unit * (group.includes(c.key) ? 0.6 : 0.35)} />
            </g>
          )
        })}
      </svg>
      <div className="absolute bottom-3 right-3 flex gap-1">
        <SmallButton onClick={() => zoom(0.7)} aria-label="Zoom in">+</SmallButton>
        <SmallButton onClick={() => zoom(1.4)} aria-label="Zoom out">−</SmallButton>
        <SmallButton onClick={() => setView(FULL)}>Reset</SmallButton>
      </div>
    </div>
  )
}
