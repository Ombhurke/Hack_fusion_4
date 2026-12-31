import { describe, expect, it } from 'vitest'
import type { MapBoundaryFeatureItem } from '../../../types/citizen'
import type { CityCase } from './operationsApi'
import { computeTalukaHotspots, findContainingTalukaKey, pointInBoundary } from './talukaHotspot'

function squarePolygon(minLon: number, minLat: number, maxLon: number, maxLat: number) {
  return {
    type: 'Polygon',
    coordinates: [
      [
        [minLon, minLat],
        [maxLon, minLat],
        [maxLon, maxLat],
        [minLon, maxLat],
        [minLon, minLat],
      ],
    ],
  }
}

const BOUNDARIES: MapBoundaryFeatureItem[] = [
  { id: 't1', code: 'T1', name: 'Nanded', geometry: squarePolygon(77.2, 19.0, 77.4, 19.2) },
  { id: 't2', code: 'T2', name: 'Ardhapur', geometry: squarePolygon(77.4, 19.0, 77.6, 19.2) },
  { id: 't3', code: 'T3', name: 'Mudkhed', geometry: squarePolygon(77.6, 19.0, 77.8, 19.2) },
]

function makeCase(overrides: Partial<CityCase> = {}): CityCase {
  return {
    grievance_id: overrides.grievance_id ?? 'g1',
    tracking_ref: overrides.tracking_ref ?? 'LS-2026-0001',
    title: 'Water leak',
    category_id: 'C001',
    category_name: 'Water Supply',
    department_id: 'D002',
    department_name: 'Water Supply Department',
    priority: 'MEDIUM',
    status: 'UNDER_REVIEW',
    is_sensitive: false,
    area_label: 'Main road',
    taluka: null,
    policy_version: null,
    shared_incident_id: null,
    location_basis: 'confirmed_point',
    position: null,
    sla_due_at: null,
    created_at: '2026-12-30T10:00:00Z',
    updated_at: '2026-12-30T10:00:00Z',
    contractor: null,
    evidence: {
      citizen_attachments: 0,
      completion_items: 0,
      pending_review: 0,
      approved: 0,
      rejected: 0,
      last_submitted_at: null,
    },
    pending_approvals: 0,
    incident_severity: null,
    incident_count: 0,
    next_permitted_action: 'REVIEW',
    recent_events: [],
    ...overrides,
  }
}

describe('talukaHotspot', () => {
  it('matches real coordinates inside polygons and respects polygon holes', () => {
    expect(findContainingTalukaKey(19.1, 77.5, BOUNDARIES)).toBe('ardhapur')
    expect(findContainingTalukaKey(19.1, 77.3, BOUNDARIES)).toBe('nanded')
    expect(findContainingTalukaKey(19.5, 77.3, BOUNDARIES)).toBeNull()

    const donut = {
      type: 'Polygon',
      coordinates: [
        [
          [0, 0],
          [10, 0],
          [10, 10],
          [0, 10],
          [0, 0],
        ],
        [
          [3, 3],
          [7, 3],
          [7, 7],
          [3, 7],
          [3, 3],
        ],
      ],
    }
    expect(pointInBoundary(1, 1, donut)).toBe(true)
    expect(pointInBoundary(5, 5, donut)).toBe(false)
  })

  it('prefers polygon containment over wrong taluka text and falls back to normalized name', () => {
    const cases = [
      makeCase({ grievance_id: 'g1', taluka: 'Nanded' }), // actually inside Ardhapur by GPS
      makeCase({ grievance_id: 'g2', taluka: 'Mudkhed Taluka' }), // no coords, fallback
    ]
    const coords = new Map([['g1', { lat: 19.1, lon: 77.5, approximate: false }]])
    const summary = computeTalukaHotspots(cases, BOUNDARIES, coords)

    expect(summary.byKey.get('ardhapur')?.active).toBe(1)
    expect(summary.byKey.get('ardhapur')?.exactPinned).toBe(1)
    expect(summary.byKey.get('nanded')?.active).toBe(0)
    expect(summary.byKey.get('mudkhed')?.active).toBe(1)
    expect(summary.byKey.get('mudkhed')?.approxPinned).toBe(0)
    expect(summary.caseTalukaKey.get('g1')).toBe('ardhapur')
  })

  it('does not mark a single low-priority issue as a red hotspot', () => {
    const cases = [makeCase({ grievance_id: 'g1', priority: 'LOW', taluka: 'Nanded' })]
    const summary = computeTalukaHotspots(cases, BOUNDARIES, new Map())
    expect(summary.byKey.get('nanded')?.level).toBe('low')
    expect(summary.byKey.get('ardhapur')?.level).toBe('none')
  })

  it('ranks hotspots by count, priority weight, and overdue SLA while ignoring resolved cases', () => {
    const now = Date.parse('2026-12-30T12:00:00Z')
    const cases = [
      makeCase({ grievance_id: 'n1', priority: 'HIGH', taluka: 'Nanded' }),
      makeCase({ grievance_id: 'n2', priority: 'HIGH', taluka: 'Nanded' }),
      makeCase({ grievance_id: 'n3', priority: 'CRITICAL', taluka: 'Nanded' }),
      makeCase({ grievance_id: 'n4', priority: 'MEDIUM', taluka: 'Nanded', sla_due_at: '2026-12-29T12:00:00Z' }),
      makeCase({ grievance_id: 'a1', priority: 'HIGH', taluka: 'Ardhapur' }),
      makeCase({ grievance_id: 'm1', priority: 'LOW', taluka: 'Mudkhed' }),
      makeCase({ grievance_id: 'm2', priority: 'CRITICAL', taluka: 'Mudkhed', status: 'RESOLVED' }),
    ]
    const summary = computeTalukaHotspots(cases, BOUNDARIES, new Map(), now)

    expect(summary.topHotspot?.key).toBe('nanded')
    expect(summary.byKey.get('nanded')?.level).toBe('hotspot')
    expect(summary.byKey.get('nanded')?.overdue).toBe(1)
    expect(summary.byKey.get('ardhapur')?.level).toBe('moderate')
    expect(summary.byKey.get('mudkhed')?.active).toBe(1)
    expect(summary.byKey.get('mudkhed')?.resolved).toBe(1)
    expect(summary.byKey.get('mudkhed')?.level).toBe('low')
  })
})
