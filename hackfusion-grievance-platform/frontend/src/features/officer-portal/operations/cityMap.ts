import hazur from './maps/hazur.json'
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
  ground: { n: number; heights: string }
  roads: { a: number; b: number; w: number; p: number[] }[]
  buildings: { h: number; p: number[][]; quiet?: boolean }[]
  enclosure: number[][]
  trees: number[]
  water: number[][]
  land: Record<'forest' | 'shrub' | 'dry' | 'farm', number[][]>
  labels: { name: string; x: number; z: number }[]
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
  /** Height of the terrain in metres. Outside the area the nearest edge counts. */
  function groundAt(x: number, z: number) {
    const n = layout.ground.n
    const [u, v] = [x / half.x, z / half.z].map((m) => Math.min(n - 1.001, Math.max(0, ((m + 1) / 2) * (n - 1))))
    const [i, j] = [Math.floor(u), Math.floor(v)]
    const [s, t] = [u - i, v - j]
    const at = (a: number, b: number) => heights[b * n + a] / 10
    return (at(i, j) * (1 - s) + at(i + 1, j) * s) * (1 - t) + (at(i, j + 1) * (1 - s) + at(i + 1, j + 1) * s) * t
  }
  function nearestRoad(from: Point) {
    let best = { road: roads[0], x: 0, z: 0, at: 0, distance: Infinity }
    for (const road of roads) {
      let before = 0
      for (let i = 1; i < road.points.length; i += 1) {
        const [p, q] = [road.points[i - 1], road.points[i]]
        const d = gap(p, q)
        const t = Math.min(1, Math.max(0, ((from.x - p.x) * (q.x - p.x) + (from.z - p.z) * (q.z - p.z)) / (d * d || 1)))
        const [x, z] = [p.x + (q.x - p.x) * t, p.z + (q.z - p.z) * t]
        const distance = Math.hypot(x - from.x, z - from.z)
        if (distance < best.distance) best = { road, x, z, at: before + d * t, distance }
        before += d
      }
    }
    return best
  }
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
      for (const road of roads) {
        if (road.a !== n && road.b !== n) continue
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
    labels: layout.labels.map((l) => ({ name: l.name, x: l.x / 10, z: l.z / 10 })),
    /** Illustrative street lights, two on each piece of street. */
    poles: roads.filter((r) => r.length > 12).flatMap((r) =>
      [0.25, 0.75].map((t, n) => ({ id: `POLE-${r.id + 1}-${n + 1}`, road: r.id, ...alongRoad(r, r.length * t, -r.w / 2 - 0.9) }))),
    groundAt,
    nearestRoad,
    streetRoute,
    /** The route of someone from outside the map: no start address is recorded, so it begins at the map's edge. */
    routeFromOutside: (side: Point, to: Point) => streetRoute(gates.length ? gates.reduce((a, b) => (gap(b, side) < gap(a, side) ? b : a)) : side, to),
    holds: (latitude: number, longitude: number) => latitude >= south && latitude <= north && longitude >= west && longitude <= east,
    locate: (latitude: number, longitude: number): Point => ({
      x: ((longitude - west) / (east - west)) * 2 * half.x - half.x,
      z: ((north - latitude) / (north - south)) * 2 * half.z - half.z,
    }),
  }
}

export type CityMap = ReturnType<typeof createMap>
export const MAPS: CityMap[] = [createMap(hazur), createMap(sggs)]
