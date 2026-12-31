import hazur from './maps/hazur.json'
import nanded from './maps/nanded.json'
import sggs from './maps/sggs.json'

/**
 * Real places as maps in metres: +X is east, +Z is south, the middle is 0, 0. Streets, buildings,
 * terrain and land use are mapped data. Every map knows its latitude and longitude.
 */
export interface Point { x: number; z: number }
export interface Road { id: number; a: number; b: number; w: number; points: Point[]; length: number }
export interface Building extends Point { h: number; area: number; rings: Point[][]; quiet: boolean }
interface Layout {
  id: string
  name: string
  bbox: number[]
  half: number[]
  /** One byte per height, `unit` metres each. */
  ground: { n: number; heights: string; unit?: number }
  roads: { a: number; b: number; w: number; p: number[] }[]
  buildings: { h: number; p: number[][]; quiet?: boolean }[]
  enclosure: number[][]
  trees: number[]
  water: number[][]
  land: Record<'forest' | 'shrub' | 'dry' | 'farm', number[][]>
  labels: { name: string; x: number; z: number }[]
  /** Named when clicked, not labelled on the map. */
  named?: { name: string; x: number; z: number }[]
  bridges?: { w: number; p: number[] }[]
}

const points = (flat: number[]): Point[] => Array.from({ length: flat.length / 2 }, (_, i) => ({ x: flat[i * 2] / 10, z: flat[i * 2 + 1] / 10 }))
const gap = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.z - b.z)

export const insideRing = (p: Point, ring: Point[]) => ring.reduce((odd, a, i) => {
  const b = ring[(i + 1) % ring.length]
  return (a.z > p.z) !== (b.z > p.z) && p.x < ((b.x - a.x) * (p.z - a.z)) / (b.z - a.z) + a.x ? !odd : odd
}, false)

/** A place on a road, `side` metres to its right. `angle` is the direction of the road. */
export function alongRoad(road: Road, metres: number, side = 0) {
  let left = Math.min(road.length, Math.max(0, metres))
  for (let i = 1; i < road.points.length; i += 1) {
    const [p, q] = [road.points[i - 1], road.points[i]]
    const d = gap(p, q)
    if (left <= d || i === road.points.length - 1) {
      const angle = Math.atan2(q.z - p.z, q.x - p.x)
      const t = d ? Math.min(1, left / d) : 0
      return { x: p.x + (q.x - p.x) * t - Math.sin(angle) * side, z: p.z + (q.z - p.z) * t + Math.cos(angle) * side, angle }
    }
    left -= d
  }
  return { ...road.points[0], angle: 0 }
}

const stretch = (road: Road, from: number, to: number): Point[] => {
  let sum = 0
  const inner = road.points.filter((p, i) => { sum += i ? gap(p, road.points[i - 1]) : 0; return sum > Math.min(from, to) + 0.1 && sum < Math.max(from, to) - 0.1 })
  return [alongRoad(road, from), ...(from <= to ? inner : inner.reverse()), alongRoad(road, to)].map(({ x, z }) => ({ x, z }))
}

function createMap(layout: Layout) {
  const [west, south, east, north] = layout.bbox
  const half = { x: layout.half[0] / 10, z: layout.half[1] / 10 }
  const roads: Road[] = layout.roads.map((r, id) => {
    const path = points(r.p)
    return { id, a: r.a, b: r.b, w: r.w / 10, points: path, length: path.slice(1).reduce((s, p, i) => s + gap(p, path[i]), 0) }
  })
  const buildings: Building[] = layout.buildings.map((b) => {
    const rings = b.p.map(points)
    const [outer] = rings
    const area = Math.abs(outer.reduce((s, p, i) => { const q = outer[(i + 1) % outer.length]; return s + p.x * q.z - q.x * p.z }, 0)) / 2
    return { h: b.h / 10, area, rings, quiet: Boolean(b.quiet), x: outer.reduce((s, p) => s + p.x, 0) / outer.length, z: outer.reduce((s, p) => s + p.z, 0) / outer.length }
  })
  const heights = Uint8Array.from(atob(layout.ground.heights), (c) => c.charCodeAt(0))
  const unit = layout.ground.unit ?? 0.1
  /** Height of the terrain in metres. Outside the area the nearest edge counts. */
  function terrainAt(x: number, z: number) {
    const n = layout.ground.n
    const [u, v] = [x / half.x, z / half.z].map((m) => Math.min(n - 1.001, Math.max(0, ((m + 1) / 2) * (n - 1))))
    const [i, j] = [Math.floor(u), Math.floor(v)]
    const [s, t] = [u - i, v - j]
    const at = (a: number, b: number) => heights[b * n + a] * unit
    return (at(i, j) * (1 - s) + at(i + 1, j) * s) * (1 - t) + (at(i, j + 1) * (1 - s) + at(i + 1, j + 1) * s) * t
  }
  /** Bridges rise from bank to bank. The rise is illustrative, the line is mapped. */
  const bridges = (layout.bridges ?? []).map((b) => {
    const path = points(b.p)
    const starts = path.reduce<number[]>((sum, p, i) => [...sum, i ? sum[i - 1] + gap(p, path[i - 1]) : 0], [])
    const length = starts[starts.length - 1]
    const [from, to] = [path[0], path[path.length - 1]].map((p) => terrainAt(p.x, p.z))
    return {
      w: b.w / 10, points: path, starts, length,
      heightAt: (t: number) => from + (to - from) * t + Math.min(6, length * 0.02) * 4 * t * (1 - t),
      left: Math.min(...path.map((p) => p.x)) - b.w / 10, right: Math.max(...path.map((p) => p.x)) + b.w / 10,
      top: Math.min(...path.map((p) => p.z)) - b.w / 10, bottom: Math.max(...path.map((p) => p.z)) + b.w / 10,
    }
  })
  /** The height on which things stand: a bridge deck where there is one, else the terrain. */
  function groundAt(x: number, z: number) {
    for (const b of bridges) {
      if (x < b.left || x > b.right || z < b.top || z > b.bottom) continue
      for (let i = 1; i < b.points.length; i += 1) {
        const [p, q] = [b.points[i - 1], b.points[i]]
        const d = b.starts[i] - b.starts[i - 1]
        const t = ((x - p.x) * (q.x - p.x) + (z - p.z) * (q.z - p.z)) / (d * d || 1)
        if (t >= 0 && t <= 1 && Math.hypot(p.x + (q.x - p.x) * t - x, p.z + (q.z - p.z) * t - z) <= b.w / 2 + 1.7) return b.heightAt((b.starts[i - 1] + d * t) / b.length)
      }
    }
    return terrainAt(x, z)
  }

  // Every building wall asks for its nearest street, so street segments are kept in 40 m squares.
  const SQUARE = 40
  const square = (x: number, z: number) => [Math.floor((x + half.x) / SQUARE), Math.floor((z + half.z) / SQUARE)]
  const squares = new Map<string, { road: Road; i: number; before: number }[]>()
  for (const road of roads) {
    let before = 0
    for (let i = 1; i < road.points.length; i += 1) {
      const [p, q] = [road.points[i - 1], road.points[i]]
      const [[ax, az], [bx, bz]] = [square(Math.min(p.x, q.x), Math.min(p.z, q.z)), square(Math.max(p.x, q.x), Math.max(p.z, q.z))]
      for (let sx = ax; sx <= bx; sx += 1) for (let sz = az; sz <= bz; sz += 1) {
        const key = `${sx},${sz}`
        const held = squares.get(key)
        if (held) held.push({ road, i, before })
        else squares.set(key, [{ road, i, before }])
      }
      before += gap(p, q)
    }
  }
  function nearestRoad(from: Point) {
    let best = { road: roads[0], x: 0, z: 0, at: 0, distance: Infinity }
    // A point beside the map starts its search at the edge of the map.
    const start = { x: Math.min(half.x, Math.max(-half.x, from.x)), z: Math.min(half.z, Math.max(-half.z, from.z)) }
    const beside = gap(start, from)
    const [cx, cz] = square(start.x, start.z)
    const rings = Math.ceil((Math.max(half.x, half.z) * 2) / SQUARE) + 1
    for (let ring = 0; ring <= rings && best.distance > (ring - 1) * SQUARE - beside; ring += 1) {
      for (let sx = cx - ring; sx <= cx + ring; sx += 1) for (let sz = cz - ring; sz <= cz + ring; sz += Math.abs(sx - cx) === ring || ring === 0 ? 1 : ring * 2) {
        for (const { road, i, before } of squares.get(`${sx},${sz}`) ?? []) {
          const [p, q] = [road.points[i - 1], road.points[i]]
          const d = gap(p, q)
          const t = Math.min(1, Math.max(0, ((from.x - p.x) * (q.x - p.x) + (from.z - p.z) * (q.z - p.z)) / (d * d || 1)))
          const [x, z] = [p.x + (q.x - p.x) * t, p.z + (q.z - p.z) * t]
          const distance = Math.hypot(x - from.x, z - from.z)
          if (distance < best.distance) best = { road, x, z, at: before + d * t, distance }
        }
      }
    }
    return best
  }
  const streetsAt = new Map<number, Road[]>()
  for (const road of roads) for (const n of new Set([road.a, road.b])) streetsAt.set(n, [...(streetsAt.get(n) ?? []), road])
  /** The shortest way along the streets. It is an illustration, not navigation or GPS. */
  function streetRoute(from: Point, to: Point): Point[] {
    const [s, e] = [nearestRoad(from), nearestRoad(to)]
    if (s.road === e.road) return [from, ...stretch(s.road, s.at, e.at), to]
    const cost = new Map<number, number>([[s.road.a, s.at], [s.road.b, s.road.length - s.at]])
    const via = new Map<number, Road>()
    const open = new Set(cost.keys())
    while (open.size) {
      const n = [...open].reduce((a, b) => ((cost.get(b) as number) < (cost.get(a) as number) ? b : a))
      open.delete(n)
      for (const road of streetsAt.get(n) ?? []) {
        const next = road.a === n ? road.b : road.a
        const total = (cost.get(n) as number) + road.length
        if (total < (cost.get(next) ?? Infinity) - 1e-6) { cost.set(next, total); via.set(next, road); open.add(next) }
      }
    }
    const toA = (cost.get(e.road.a) ?? Infinity) + e.at
    const toB = (cost.get(e.road.b) ?? Infinity) + e.road.length - e.at
    // A road that the tracing left unconnected is reached in a straight line.
    if (Math.min(toA, toB) === Infinity) return [from, to]
    let n = toA < toB ? e.road.a : e.road.b
    const back: Point[][] = [stretch(e.road, n === e.road.a ? 0 : e.road.length, e.at)]
    for (let road = via.get(n); road; road = via.get(n)) {
      const start = road.a === n ? road.b : road.a
      back.push(stretch(road, start === road.a ? 0 : road.length, start === road.a ? road.length : 0))
      n = start
    }
    back.push(stretch(s.road, s.at, n === s.road.a ? 0 : s.road.length))
    return [from, ...back.reverse().flat(), to]
  }

  /** Streets that run off the map. Someone who comes from outside enters at one of these. */
  const gates = roads.flatMap((r) => [r.points[0], r.points[r.points.length - 1]]).filter((p) => half.x - Math.abs(p.x) < 8 || half.z - Math.abs(p.z) < 8)

  return {
    id: layout.id,
    name: layout.name,
    half,
    roads,
    buildings,
    /** The ring of buildings around the shrine: its outer and its inner line. */
    enclosure: layout.enclosure.map(points),
    trees: points(layout.trees),
    water: layout.water.map(points),
    land: { forest: layout.land.forest.map(points), shrub: layout.land.shrub.map(points), dry: layout.land.dry.map(points), farm: layout.land.farm.map(points) },
    bridges,
    labels: layout.labels.map((l) => ({ name: l.name, x: l.x / 10, z: l.z / 10 })),
    /** Every place whose name is known, also those without a label. */
    places: [...layout.labels, ...(layout.named ?? [])].map((l) => ({ name: l.name, x: l.x / 10, z: l.z / 10 })),
    /** Illustrative street lights, two on each piece of street. */
    poles: roads.filter((r) => r.length > 12).flatMap((r) =>
      [0.25, 0.75].map((t, n) => ({ id: `POLE-${r.id + 1}-${n + 1}`, road: r.id, ...alongRoad(r, r.length * t, -r.w / 2 - 0.9) }))),
    terrainAt,
    groundAt,
    nearestRoad,
    streetRoute,
    /** The route of someone from outside the map: no start address is recorded, so it begins at the map's edge. */
    routeFromOutside: (side: Point, to: Point) => streetRoute(gates.length ? gates.reduce((a, b) => (gap(b, side) < gap(a, side) ? b : a)) : side, to),
    holds: (latitude: number, longitude: number) => latitude >= south && latitude <= north && longitude >= west && longitude <= east,
    /** The opposite of `locate`. */
    coordinates: ({ x, z }: Point) => ({
      latitude: north - ((z + half.z) / (2 * half.z)) * (north - south),
      longitude: west + ((x + half.x) / (2 * half.x)) * (east - west),
    }),
    locate: (latitude: number, longitude: number): Point => ({
      x: ((longitude - west) / (east - west)) * 2 * half.x - half.x,
      z: ((north - latitude) / (north - south)) * 2 * half.z - half.z,
    }),
  }
}

export type CityMap = ReturnType<typeof createMap>
export const MAPS: CityMap[] = [createMap(hazur), createMap(sggs), createMap(nanded)]
