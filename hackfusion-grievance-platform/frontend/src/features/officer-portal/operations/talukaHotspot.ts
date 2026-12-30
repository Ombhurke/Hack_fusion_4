import type { MapBoundaryFeatureItem } from '../../../types/citizen'
import type { CityCase } from './operationsApi'

export type HotspotLevel = 'none' | 'low' | 'moderate' | 'high' | 'hotspot'

export interface HotspotPalette {
  level: HotspotLevel
  label: string
  fill: string
  stroke: string
  badgeBg: string
  badgeText: string
  dot: string
}

export const HOTSPOT_LEVELS: Record<HotspotLevel, HotspotPalette> = {
  hotspot: {
    level: 'hotspot',
    label: 'Hotspot',
    fill: '#dc2626',
    stroke: '#991b1b',
    badgeBg: '#fef2f2',
    badgeText: '#991b1b',
    dot: '#dc2626',
  },
  high: {
    level: 'high',
    label: 'High',
    fill: '#f97316',
    stroke: '#c2410c',
    badgeBg: '#fff7ed',
    badgeText: '#c2410c',
    dot: '#f97316',
  },
  moderate: {
    level: 'moderate',
    label: 'Moderate',
    fill: '#eab308',
    stroke: '#a16207',
    badgeBg: '#fefce8',
    badgeText: '#854d0e',
    dot: '#eab308',
  },
  low: {
    level: 'low',
    label: 'Low',
    fill: '#10b981',
    stroke: '#047857',
    badgeBg: '#ecfdf5',
    badgeText: '#065f46',
    dot: '#10b981',
  },
  none: {
    level: 'none',
    label: 'Clear',
    fill: '#cbd5e1',
    stroke: '#64748b',
    badgeBg: '#f8fafc',
    badgeText: '#475569',
    dot: '#94a3b8',
  },
}

const PRIORITY_WEIGHT: Record<string, number> = {
  CRITICAL: 4,
  HIGH: 3,
  MEDIUM: 2,
  LOW: 1,
}

export interface TalukaHotspotStat {
  key: string
  name: string
  total: number
  active: number
  resolved: number
  critical: number
  high: number
  medium: number
  low: number
  overdue: number
  weightedScore: number
  ratio: number
  level: HotspotLevel
  exactPinned: number
  approxPinned: number
}

export interface HotspotSummary {
  byKey: Map<string, TalukaHotspotStat>
  caseTalukaKey: Map<string, string>
  ranked: TalukaHotspotStat[]
  topHotspot: TalukaHotspotStat | null
  maxScore: number
  totalActive: number
  unmatchedCount: number
}

export function normalizeTalukaKey(name: string): string {
  return name
    .trim()
    .toLowerCase()
    .replace(/\s+(taluka|tehsil|sub[- ]?district)$/i, '')
    .trim()
}

function pointInRing(lat: number, lon: number, ring: unknown): boolean {
  if (!Array.isArray(ring) || ring.length < 3) return false
  let inside = false
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
    const a = ring[i]
    const b = ring[j]
    if (!Array.isArray(a) || !Array.isArray(b) || a.length < 2 || b.length < 2) continue
    const xi = Number(a[0])
    const yi = Number(a[1])
    const xj = Number(b[0])
    const yj = Number(b[1])
    if (
      yi > lat !== yj > lat &&
      lon < ((xj - xi) * (lat - yi)) / (yj - yi) + xi
    ) {
      inside = !inside
    }
  }
  return inside
}

function pointInPolygonCoords(lat: number, lon: number, polygon: unknown): boolean {
  if (!Array.isArray(polygon) || polygon.length === 0) return false
  if (!pointInRing(lat, lon, polygon[0])) return false
  for (let h = 1; h < polygon.length; h += 1) {
    if (pointInRing(lat, lon, polygon[h])) return false
  }
  return true
}

/** Check whether a real `(lat, lon)` falls inside a GeoJSON Polygon or MultiPolygon. */
export function pointInBoundary(
  lat: number,
  lon: number,
  geometry: Record<string, unknown>,
): boolean {
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) return false
  const geomType = geometry.type
  const coords = geometry.coordinates
  if (!Array.isArray(coords)) return false
  if (geomType === 'Polygon') {
    return pointInPolygonCoords(lat, lon, coords)
  }
  if (geomType === 'MultiPolygon') {
    return coords.some((poly) => pointInPolygonCoords(lat, lon, poly))
  }
  return false
}

/** Find the verified taluka polygon that truly contains `(lat, lon)`. */
export function findContainingTalukaKey(
  lat: number,
  lon: number,
  boundaries: MapBoundaryFeatureItem[],
): string | null {
  for (const b of boundaries) {
    if (pointInBoundary(lat, lon, b.geometry)) {
      return normalizeTalukaKey(b.name)
    }
  }
  return null
}

function isResolvedCase(c: CityCase): boolean {
  return c.status === 'RESOLVED' || c.status === 'CLOSED'
}

function isOverdueCase(c: CityCase, nowMs: number): boolean {
  if (isResolvedCase(c)) return false
  const sla = c.sla_due_at ? Date.parse(c.sla_due_at) : Number.NaN
  const deadline = c.contractor?.resolution_deadline
    ? Date.parse(c.contractor.resolution_deadline)
    : Number.NaN
  return (Number.isFinite(sla) && sla < nowMs) || (Number.isFinite(deadline) && deadline < nowMs)
}

function classifyHotspotLevel(stat: Omit<TalukaHotspotStat, 'ratio' | 'level'>, maxScore: number): HotspotLevel {
  if (stat.active === 0) return 'none'
  const ratio = maxScore > 0 ? stat.weightedScore / maxScore : 0
  if (
    (ratio >= 0.75 && (stat.active >= 3 || stat.critical > 0 || stat.overdue > 0)) ||
    stat.critical >= 2
  ) {
    return 'hotspot'
  }
  if ((ratio >= 0.45 && stat.active >= 2) || stat.critical > 0 || stat.overdue > 0) {
    return 'high'
  }
  if ((ratio >= 0.2 && stat.active >= 2) || stat.high > 0) {
    return 'moderate'
  }
  return 'low'
}

/**
 * Compute real-time hotspot condition per verified taluka.
 * Uses exact point-in-polygon matching when a case has real GPS or geocoded coordinates,
 * and falls back to the normalized `taluka` field only when coordinates are unavailable.
 */
export function computeTalukaHotspots(
  cases: CityCase[],
  boundaries: MapBoundaryFeatureItem[],
  resolvedCoords: Map<string, { lat: number; lon: number; approximate: boolean }>,
  nowMs = Date.now(),
): HotspotSummary {
  const raw = new Map<string, Omit<TalukaHotspotStat, 'ratio' | 'level'>>()
  for (const b of boundaries) {
    const key = normalizeTalukaKey(b.name)
    if (!raw.has(key)) {
      raw.set(key, {
        key,
        name: b.name,
        total: 0,
        active: 0,
        resolved: 0,
        critical: 0,
        high: 0,
        medium: 0,
        low: 0,
        overdue: 0,
        weightedScore: 0,
        exactPinned: 0,
        approxPinned: 0,
      })
    }
  }

  const caseTalukaKey = new Map<string, string>()
  let unmatchedCount = 0
  let totalActive = 0

  for (const c of cases) {
    const resolved = resolvedCoords.get(c.grievance_id)
    let key: string | null = null

    if (resolved) {
      key = findContainingTalukaKey(resolved.lat, resolved.lon, boundaries)
    }
    if (!key && c.taluka) {
      const candidate = normalizeTalukaKey(c.taluka)
      if (raw.has(candidate)) {
        key = candidate
      }
    }

    const active = !isResolvedCase(c)
    if (active) totalActive += 1

    if (!key) {
      unmatchedCount += 1
      continue
    }

    const stat = raw.get(key)
    if (!stat) {
      unmatchedCount += 1
      continue
    }

    caseTalukaKey.set(c.grievance_id, key)
    stat.total += 1
    if (resolved) {
      if (resolved.approximate) stat.approxPinned += 1
      else stat.exactPinned += 1
    }

    if (!active) {
      stat.resolved += 1
      continue
    }

    stat.active += 1
    const priority = (c.priority || 'MEDIUM').toUpperCase()
    if (priority === 'CRITICAL') stat.critical += 1
    else if (priority === 'HIGH') stat.high += 1
    else if (priority === 'MEDIUM') stat.medium += 1
    else stat.low += 1

    const overdue = isOverdueCase(c, nowMs)
    if (overdue) stat.overdue += 1

    stat.weightedScore += (PRIORITY_WEIGHT[priority] ?? 2) + (overdue ? 1 : 0)
  }

  const maxScore = Math.max(0, ...Array.from(raw.values(), (s) => s.weightedScore))
  const byKey = new Map<string, TalukaHotspotStat>()
  const ranked: TalukaHotspotStat[] = []

  for (const stat of raw.values()) {
    const ratio = maxScore > 0 ? stat.weightedScore / maxScore : 0
    const enriched: TalukaHotspotStat = {
      ...stat,
      ratio,
      level: classifyHotspotLevel(stat, maxScore),
    }
    byKey.set(stat.key, enriched)
    ranked.push(enriched)
  }

  ranked.sort((a, b) => {
    if (b.weightedScore !== a.weightedScore) return b.weightedScore - a.weightedScore
    if (b.active !== a.active) return b.active - a.active
    return a.name.localeCompare(b.name)
  })

  const topHotspot = ranked.find((r) => r.active > 0) ?? null

  return {
    byKey,
    caseTalukaKey,
    ranked,
    topHotspot,
    maxScore,
    totalActive,
    unmatchedCount,
  }
}
