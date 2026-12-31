import type { StationId } from './liveOfficeApi'

export interface OfficePoint {
  x: number
  y: number
}

export interface OfficeStationLayout {
  stationId: StationId
  shortLabel: string
  /** Grid coordinates inside the 860 x 460 cohesive pixel-art office floor plan */
  x: number
  y: number
  width: number
  height: number
  /** Standing anchor point on the walkable floor directly facing this workstation */
  avatarX: number
  avatarY: number
  /** Corridor entry Y used by Manhattan waypoint pathfinding */
  corridorY: number
  zone: 'north' | 'center' | 'south'
}

export const OFFICE_VIEWBOX = { width: 860, height: 460 } as const

/** Main horizontal walkable corridor coordinates connecting north, center, and south zones. */
export const CORRIDOR_NORTH_Y = 176
export const CORRIDOR_SOUTH_Y = 278

export const OFFICE_STATION_LAYOUT: readonly OfficeStationLayout[] = [
  {
    stationId: 'intake',
    shortLabel: 'Intake Desk',
    x: 26,
    y: 50,
    width: 152,
    height: 102,
    avatarX: 102,
    avatarY: 174,
    corridorY: CORRIDOR_NORTH_Y,
    zone: 'north',
  },
  {
    stationId: 'evidence',
    shortLabel: 'Evidence Lab',
    x: 190,
    y: 50,
    width: 152,
    height: 102,
    avatarX: 266,
    avatarY: 174,
    corridorY: CORRIDOR_NORTH_Y,
    zone: 'north',
  },
  {
    stationId: 'memory',
    shortLabel: 'Memory Library',
    x: 354,
    y: 50,
    width: 152,
    height: 102,
    avatarX: 430,
    avatarY: 174,
    corridorY: CORRIDOR_NORTH_Y,
    zone: 'north',
  },
  {
    stationId: 'contacts',
    shortLabel: 'Contacts',
    x: 518,
    y: 50,
    width: 152,
    height: 102,
    avatarX: 594,
    avatarY: 174,
    corridorY: CORRIDOR_NORTH_Y,
    zone: 'north',
  },
  {
    stationId: 'field_ops',
    shortLabel: 'Field & Visit',
    x: 682,
    y: 50,
    width: 152,
    height: 102,
    avatarX: 758,
    avatarY: 174,
    corridorY: CORRIDOR_NORTH_Y,
    zone: 'north',
  },
  {
    stationId: 'queue',
    shortLabel: 'Queue Board',
    x: 26,
    y: 298,
    width: 187,
    height: 118,
    avatarX: 120,
    avatarY: 280,
    corridorY: CORRIDOR_SOUTH_Y,
    zone: 'south',
  },
  {
    stationId: 'comms',
    shortLabel: 'Comms PC',
    x: 233,
    y: 298,
    width: 187,
    height: 118,
    avatarX: 326,
    avatarY: 280,
    corridorY: CORRIDOR_SOUTH_Y,
    zone: 'south',
  },
  {
    stationId: 'feedback',
    shortLabel: 'Citizen Feedback',
    x: 440,
    y: 298,
    width: 187,
    height: 118,
    avatarX: 534,
    avatarY: 280,
    corridorY: CORRIDOR_SOUTH_Y,
    zone: 'south',
  },
  {
    stationId: 'officer_review',
    shortLabel: 'Officer Review',
    x: 647,
    y: 298,
    width: 187,
    height: 118,
    avatarX: 740,
    avatarY: 280,
    corridorY: CORRIDOR_SOUTH_Y,
    zone: 'south',
  },
  {
    stationId: 'avatar',
    shortLabel: 'Employee Desk',
    x: 348,
    y: 192,
    width: 164,
    height: 70,
    avatarX: 538,
    avatarY: 226,
    corridorY: 226,
    zone: 'center',
  },
] as const

export function getStationLayout(stationId: StationId): OfficeStationLayout {
  return (
    OFFICE_STATION_LAYOUT.find((s) => s.stationId === stationId) ??
    OFFICE_STATION_LAYOUT[OFFICE_STATION_LAYOUT.length - 1]
  )
}

/**
 * Compute walkable corridor waypoints between two stations so the pixel avatar
 * glides smoothly along office pathways instead of cutting through desks.
 */
export function computeWalkPath(fromStation: StationId, toStation: StationId): OfficePoint[] {
  const from = getStationLayout(fromStation)
  const to = getStationLayout(toStation)
  if (from.stationId === to.stationId) {
    return [{ x: to.avatarX, y: to.avatarY }]
  }

  const pts: OfficePoint[] = []
  // Step out to origin corridor lane
  if (Math.abs(from.avatarY - from.corridorY) > 2) {
    pts.push({ x: from.avatarX, y: from.corridorY })
  }

  if (from.corridorY === to.corridorY) {
    pts.push({ x: to.avatarX, y: to.corridorY })
  } else {
    // Route around center AI hub desk via left (x=234) or right (x=644) vertical aisle
    const useLeftAisle = from.avatarX + to.avatarX < OFFICE_VIEWBOX.width
    const aisleX = useLeftAisle ? 234 : 644
    pts.push({ x: aisleX, y: from.corridorY })
    pts.push({ x: aisleX, y: to.corridorY })
    pts.push({ x: to.avatarX, y: to.corridorY })
  }

  const last = pts[pts.length - 1]
  if (!last || Math.abs(last.x - to.avatarX) > 1 || Math.abs(last.y - to.avatarY) > 1) {
    pts.push({ x: to.avatarX, y: to.avatarY })
  }
  return pts
}

export function formatRelativeAge(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return 'none recorded'
  if (seconds < 5) return 'just now'
  if (seconds < 60) return `${Math.round(seconds)}s ago`
  if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`
  return `${Math.round(seconds / 3600)}h ago`
}

export function formatStatusTone(
  status: string,
): 'success' | 'warning' | 'danger' | 'info' | 'neutral' {
  const s = status.toUpperCase()
  if (
    s === 'READY' ||
    s === 'COMPLETED' ||
    s === 'APPROVED' ||
    s === 'ACTIVE' ||
    s === 'SUCCEEDED' ||
    s === 'ACCEPTED' ||
    s === 'SENT' ||
    s === 'DELIVERED' ||
    s === 'READ'
  ) {
    return 'success'
  }
  if (
    s === 'WAITING' ||
    s === 'PENDING' ||
    s === 'PENDING_REVIEW' ||
    s === 'PENDING_CONFIRMATION' ||
    s === 'PROVIDER_NOT_CONFIGURED' ||
    s === 'EMPTY_RECALL' ||
    s === 'NOT_CONFIGURED' ||
    s === 'DEGRADED' ||
    s === 'STALE' ||
    s === 'RESCHEDULED' ||
    s === 'RESOLUTION_PENDING_REVIEW' ||
    s === 'TRIAGE_PENDING'
  ) {
    return 'warning'
  }
  if (
    s === 'FAILED' ||
    s === 'DEAD_LETTER' ||
    s === 'BLOCKED' ||
    s === 'REJECTED' ||
    s === 'REVOKED' ||
    s === 'CANCELLED' ||
    s === 'OFFLINE'
  ) {
    return 'danger'
  }
  if (
    s === 'LEASED' ||
    s === 'RUNNING' ||
    s === 'IN_PROGRESS' ||
    s === 'ASSIGNED' ||
    s === 'QUEUED' ||
    s === 'SCHEDULED'
  ) {
    return 'info'
  }
  return 'neutral'
}
