// Shrinks the real map of Nanded for the public landing page. Run: node scripts/build-landing-city.mjs
// Source: operations/maps/nanded.json (OpenStreetMap and Overture data, ODbL, see public/city/nanded-CREDITS.txt).
// Everything is rounded to whole metres. The terrain is left out, so the model is flat.
import { readFileSync, writeFileSync } from 'node:fs'

const read = (path) => new URL(path, import.meta.url)
const map = JSON.parse(readFileSync(read('../src/features/officer-portal/operations/maps/nanded.json')))
const metres = (flat) => flat.map((v) => Math.round(v / 10))

/** The street of the example report, where on it the light stands, and where the repair truck starts. */
const STREET = [-27, -322]
const LIGHT_X = -14
const START = [445, -607]

const roads = map.roads.map((r) => ({ ...r, path: Array.from({ length: r.p.length / 2 }, (_, i) => [r.p[i * 2] / 10, r.p[i * 2 + 1] / 10]) }))
const gap = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1])
const nearest = (to) => {
  let best = { d: Infinity }
  for (const road of roads) for (const node of [road.a, road.b]) {
    const at = node === road.a ? road.path[0] : road.path.at(-1)
    if (gap(at, to) < best.d) best = { d: gap(at, to), node }
  }
  return best.node
}
const [from, to] = [nearest(START), nearest(STREET)]
const cost = new Map([[from, 0]])
const via = new Map()
const open = new Set([from])
while (open.size) {
  const n = [...open].reduce((a, b) => (cost.get(b) < cost.get(a) ? b : a))
  open.delete(n)
  for (const road of roads) {
    if (road.a !== n && road.b !== n) continue
    const next = road.a === n ? road.b : road.a
    const total = cost.get(n) + road.path.slice(1).reduce((s, p, i) => s + gap(p, road.path[i]), 0)
    if (total < (cost.get(next) ?? Infinity)) { cost.set(next, total); via.set(next, road); open.add(next) }
  }
}
const route = []
for (let n = to; n !== from;) {
  const road = via.get(n)
  if (!road) throw new Error('No way along the streets from START to STREET')
  const forward = road.b === n
  route.unshift(...(forward ? road.path : [...road.path].reverse()).slice(0, -1))
  if (n === to) route.push(forward ? road.path.at(-1) : road.path[0])
  n = forward ? road.a : road.b
}

// The last street runs west. The way ends beside the light.
while (route.at(-2)[0] < LIGHT_X) route.pop()
const [before, after] = route.splice(-2)
const part = (before[0] - LIGHT_X) / (before[0] - after[0])
route.push(before, [LIGHT_X, before[1] + (after[1] - before[1]) * part])

const city = {
  buildings: map.buildings.map((b) => [Math.round(b.h / 10), ...metres(b.p[0])]),
  roads: [...map.roads, ...map.bridges].map((r) => [Math.round(r.w / 10), ...metres(r.p)]),
  water: map.water.map(metres),
  trees: metres(map.trees),
  route: route.flat().map((v) => Math.round(v * 10) / 10),
}
writeFileSync(read('../src/features/public/landing/city.json'), JSON.stringify(city))
console.log(`route ${Math.round(cost.get(to))} m, ${JSON.stringify(city).length} bytes`, city.route.slice(0, 4), city.route.slice(-8))
