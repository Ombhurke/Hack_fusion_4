// Turns a Mini Skyline 3MF of a real place into the data that the city uses.
// Run: node scripts/build-city-map.mjs <hazur|sggs|nanded> <path to the .3mf, .3mf.zip or project .zip>
// A project of several tiles becomes one map: each tile goes to its recorded row and column.
// Output is in metres from the middle of the map: +X is east, +Z is south, Y is up.
// The model records its own latitude and longitude, so a confirmed point lands on its true place.
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import * as THREE from 'three'
import { GLTFExporter } from 'three/examples/jsm/exporters/GLTFExporter.js'
import { unzipSync } from 'three/examples/jsm/libs/fflate.module.js'
import { mergeVertices, toCreasedNormals } from 'three/examples/jsm/utils/BufferGeometryUtils.js'

globalThis.FileReader = class {
  readAsArrayBuffer(blob) { void blob.arrayBuffer().then((b) => { this.result = b; this.onloadend?.() }) }
}
const OUT = new URL('../public/city/', import.meta.url)
/** Names are those of OpenStreetMap at that point. */
const PLACES = {
  hazur: {
    name: 'Hazur Sahib, Nanded',
    labels: [['Takht Sachkhand Sri Hazur Sahib', 19.15238, 77.31896], ['Jija Mata Hospital', 19.15167, 77.31609]],
  },
  sggs: {
    name: 'SGGS Institute, Vishnupuri',
    labels: [['SGGS Institute, Administrative Building', 19.11157, 77.29307], ['Dr. Shankarrao Chavan Govt. Medical College (blood bank)', 19.11067, 77.29087], ['NH 361 / NH 50', 19.113159, 77.293136]],
    // South of the highway lies the campus, which has no shop fronts.
    quiet: (x, z) => z > -70 - x * 0.668,
  },
  nanded: {
    name: 'Nanded city and Godavari',
    labels: [['SP Office', 19.154569, 77.3090285], ['Rayat General Hospital', 19.155925, 77.305928], ['Mathurai Hospital', 19.157549, 77.30493], ['Galaxy Hospital', 19.152335, 77.307983], ['Godavari River', 19.146, 77.2985]],
    // Named when the building is clicked. As labels they would cover the map.
    named: [
      ['Bokare Hospital', 19.157964, 77.308152],
      ['Toshniwal Chest Hospital Maternity and Nursing Home', 19.158919, 77.308634],
      ['Motewar Netrlaya', 19.158809, 77.307584],
      ['Mahale Hospital', 19.151658, 77.307952],
      ['Tungenwar Orthopaedic and Maternity Hospital', 19.15619, 77.307008],
      ['Dr Komawar Hospital', 19.158943, 77.306995],
      ['Kadam Hospital', 19.157055, 77.308181],
      ['Lotus Hospital and Critical Care Centre', 19.158241, 77.308951],
      ['Jayashree Ent and Maternity Nursing Home', 19.157701, 77.308871],
      ['Vishwa Institute Urology and Kidney Centre', 19.155113, 77.306625],
      ['Kardile Hospital', 19.150203, 77.309265],
      ['Marathwada Children Hospital', 19.151235, 77.30859],
      ['Motewar Hospital', 19.156572, 77.307015],
      ['Patil Hospital', 19.157936, 77.306463],
      ['Arham Hospital Maternity & Surgical Home', 19.153952, 77.308303],
      ['Sai Netralaya Hospital', 19.154975, 77.306508],
      ['Patil Eye Hospital and Maternity Home', 19.157743, 77.308388],
      ['Ashtvinayak Hospital and ICU', 19.158487, 77.308667],
      ['Umrekar Multispeciality Hospital', 19.158047, 77.307799],
      ['Dr. Santosh Malpani Hospital', 19.156871, 77.305972],
      ['Gayakwad Hospital', 19.150942, 77.308345],
      ['Shree Yogeshwari Hospital', 19.152223, 77.308781],
      ['Omsai Surgical and Leproscopy Centre', 19.150404, 77.308751],
      ['Mangalmurti Hospital', 19.158627, 77.307806],
      ['Shri Chidrawar Super Specality Hospital', 19.15791, 77.308593],
      ['Rayet Hospital', 19.155136, 77.307919],
      ['Vighnharta Hospital', 19.151279, 77.308928],
      ['Katte Hospital', 19.15109, 77.308559],
      ['Bannalikar Children\'s Hospital', 19.158426, 77.307286],
      ['Jeevan Jyoti Hospital', 19.154032, 77.30917],
      ['Sanvedana Skin Care Hospital', 19.158946, 77.307462],
      ['Adhav Hospitals Nirmal Neurocare And Superspeciality Center', 19.158756, 77.307563],
    ],
    // OpenStreetMap ways marked as bridges. The print lays them flat, so they are lifted off the water. Widths are estimates.
    bridges: [
      { w: 8.5, line: [[19.150347, 77.3091211], [19.1489462, 77.3086213], [19.1489013, 77.3086093], [19.1488385, 77.308596], [19.1484475, 77.308533], [19.1484258, 77.3085298], [19.1458301, 77.3083293], [19.1450297, 77.3082716], [19.1442137, 77.3081938], [19.1441527, 77.3081873], [19.1439503, 77.3081635], [19.1438909, 77.3081481], [19.1437964, 77.3081203], [19.1436792, 77.3080695], [19.143597, 77.3080324], [19.1434943, 77.3079634], [19.1433907, 77.3078758], [19.1432948, 77.3077753], [19.1429534, 77.3071896]] },
      { w: 8.5, line: [[19.1430157, 77.3071247], [19.1433315, 77.3076407], [19.1433475, 77.3076615], [19.1433629, 77.3076766], [19.1435581, 77.3078436], [19.1436166, 77.307888], [19.1436805, 77.3079241], [19.1437291, 77.3079487], [19.1438691, 77.3079977], [19.1438978, 77.3080059], [19.1439276, 77.3080117], [19.1454429, 77.3081604], [19.1454758, 77.3081631], [19.1469404, 77.3082583], [19.1486114, 77.3083978], [19.1486456, 77.3084032], [19.148676, 77.3084099], [19.1491777, 77.3085628], [19.1492246, 77.3085802], [19.1492715, 77.3086016], [19.1503864, 77.309037]] },
      { w: 7, line: [[19.1439393, 77.2913611], [19.1446488, 77.2914416], [19.1461767, 77.291632], [19.1474182, 77.2917822]] },
      { w: 5, line: [[19.1528636, 77.3008619], [19.1532253, 77.30119]] },
      { w: 5, line: [[19.1562559, 77.3004432], [19.15609, 77.3004294]] },
      { w: 6.5, line: [[19.1558497, 77.2976605], [19.1559974, 77.2978495]] },
      { w: 5, line: [[19.1502638, 77.3011827], [19.1503827, 77.301436]] },
    ],
    treeGap: 13,
  },
}
const [, , id, source] = process.argv
const PLACE = PLACES[id]
if (!PLACE || !source) throw new Error('Usage: node scripts/build-city-map.mjs <hazur|sggs|nanded> <file>')
const LAYOUT = new URL(`../src/features/officer-portal/operations/maps/${id}.json`, import.meta.url)
mkdirSync(new URL('.', LAYOUT), { recursive: true })
mkdirSync(OUT, { recursive: true })

const files = unzipSync(readFileSync(source))
const decode = (data) => new TextDecoder().decode(data)
const project = files['project-manifest.json'] && JSON.parse(decode(files['project-manifest.json']))
if (project && (project.coordinates.frameRotationDegrees || project.chunks.some((c) => c.plates.length !== 1))) throw new Error('This project layout is not supported.')
const plates = project ? Object.fromEntries([...new Set(project.chunks.map((c) => c.plates[0].path))].map((path) => [path, unzipSync(files[path])])) : { '': files }
const recordOf = (all) => JSON.parse(decode(all['Metadata/miniskylines_sources.json']))
const mmPerMetre = project?.layout.sizing.mmPerMeter
const { widthMeters, heightMeters } = project
  ? { widthMeters: project.layout.sizing.printedWidthMm / mmPerMetre, heightMeters: project.layout.sizing.printedHeightMm / mmPerMetre }
  : recordOf(files).browserGeneration.dataSourceMap.selection
const SCALE = widthMeters / 160 // every model is printed 160 mm wide
const [west, south, east, north] = project
  ? ['west', 'south', 'east', 'north'].map((side) => project.coordinates.bounds[side])
  : recordOf(files).browserGeneration.sourceProvenance.bbox
const parts = {}
for (const [path, plate] of Object.entries(plates)) {
  const objects = new Map([...decode(plate['3D/3dmodel.model']).matchAll(/<object id="(\d+)"[^>]*? name="([^"]*)"[^>]*>(.*?)<\/object>/gs)].map(([, key, name, body]) => [key, { name: name.replace(/&amp;/g, '&'), body }]))
  /** Every tile has its own middle at 0, 0. Its place on the print plate means nothing here. */
  const tiles = !project ? [{ keys: [...objects.keys()], dx: 0, dz: 0 }] : project.chunks.filter((c) => c.plates[0].path === path).map((c) => {
    const { u0, u1, v0, v1 } = c.projectCellBounds
    return {
      keys: [...objects.get(String(c.plates[0].wrapperId)).body.matchAll(/objectid="(\d+)"/g)].map((m) => m[1]),
      dx: ((u0 + u1) / 2 - 0.5) * widthMeters, dz: ((v0 + v1) / 2 - 0.5) * heightMeters,
    }
  })
  for (const { keys, dx, dz } of tiles) for (const key of keys) {
    const { name, body } = objects.get(key)
    const part = (parts[name] ??= { v: [], f: [] })
    const first = part.v.length
    for (const m of body.matchAll(/<vertex x="([^"]+)" y="([^"]+)" z="([^"]+)"/g)) part.v.push([m[1] * SCALE + dx, m[3] * SCALE, -m[2] * SCALE + dz])
    for (const m of body.matchAll(/<triangle v1="(\d+)" v2="(\d+)" v3="(\d+)"/g)) part.f.push([+m[1] + first, +m[2] + first, +m[3] + first])
  }
}
const HX = widthMeters / 2
const HZ = heightMeters / 2
const toMap = (lat, lon) => [((lon - west) / (east - west)) * 2 * HX - HX, ((north - lat) / (north - south)) * 2 * HZ - HZ]
const normal = ({ v }, [a, b, c]) => {
  const [p, q, r] = [v[a], v[b], v[c]]
  const u = [q[0] - p[0], q[1] - p[1], q[2] - p[2]]
  const w = [r[0] - p[0], r[1] - p[1], r[2] - p[2]]
  const n = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]]
  const l = Math.hypot(...n) || 1
  return n.map((x) => x / l)
}
const tops = (part) => (part?.f ?? []).filter((t) => normal(part, t)[1] > 0.5)
function components(part) {
  const parent = part.v.map((_, i) => i)
  const find = (i) => { while (parent[i] !== i) { parent[i] = parent[parent[i]]; i = parent[i] } return i }
  for (const [a, b, c] of part.f) { parent[find(b)] = find(a); parent[find(c)] = find(a) }
  const groups = new Map()
  for (const t of part.f) { const k = find(t[0]); groups.get(k)?.push(t) ?? groups.set(k, [t]) }
  return [...groups.values()]
}

// --- Raster helpers, half a metre per cell ---------------------------------------------------
const CELL = 0.5
// A square raster that holds the longer side. The shorter side leaves an empty margin.
const HALF = Math.max(HX, HZ)
const N = Math.ceil((HALF * 2) / CELL)
const cell = (m) => Math.min(N - 1, Math.max(0, Math.floor((m + HALF) / CELL)))
function paint(grid, p, q, r, each) {
  const [x0, x1] = [Math.min(p[0], q[0], r[0]), Math.max(p[0], q[0], r[0])].map(cell)
  const [z0, z1] = [Math.min(p[2], q[2], r[2]), Math.max(p[2], q[2], r[2])].map(cell)
  const d = (q[2] - r[2]) * (p[0] - r[0]) + (r[0] - q[0]) * (p[2] - r[2])
  if (Math.abs(d) < 1e-9) return
  for (let j = z0; j <= z1; j += 1) for (let i = x0; i <= x1; i += 1) {
    const x = (i + 0.5) * CELL - HALF
    const z = (j + 0.5) * CELL - HALF
    const a = ((q[2] - r[2]) * (x - r[0]) + (r[0] - q[0]) * (z - r[2])) / d
    const b = ((r[2] - p[2]) * (x - r[0]) + (p[0] - r[0]) * (z - r[2])) / d
    if (a >= -1e-6 && b >= -1e-6 && a + b <= 1 + 1e-6) grid[j * N + i] = each ? each(a * p[1] + b * q[1] + (1 - a - b) * r[1], grid[j * N + i]) : 1
  }
}
const mask = (...names) => {
  const grid = new Uint8Array(N * N)
  for (const name of names) for (const [a, b, c] of tops(parts[name])) paint(grid, parts[name].v[a], parts[name].v[b], parts[name].v[c])
  return grid
}
/** Metres to the nearest filled cell (3-4 chamfer, close enough for spacing). */
function distance(grid) {
  const d = Float32Array.from(grid, (g) => (g ? 0 : 1e6))
  const relax = (i, j, di, dj, w) => {
    const [x, y] = [i + di, j + dj]
    if (x >= 0 && y >= 0 && x < N && y < N) d[j * N + i] = Math.min(d[j * N + i], d[y * N + x] + w)
  }
  for (let j = 0; j < N; j += 1) for (let i = 0; i < N; i += 1) { relax(i, j, -1, 0, 1); relax(i, j, 0, -1, 1); relax(i, j, -1, -1, 1.41); relax(i, j, 1, -1, 1.41) }
  for (let j = N - 1; j >= 0; j -= 1) for (let i = N - 1; i >= 0; i -= 1) { relax(i, j, 1, 0, 1); relax(i, j, 0, 1, 1); relax(i, j, 1, 1, 1.41); relax(i, j, -1, 1, 1.41) }
  return d.map((x) => x * CELL)
}

// --- Terrain: one height every 4 m, taken from the open ground ---------------------------------
const roadMask = mask('Roads')
const toWater = distance(mask('Water'))
/** The part of every bridge that crosses water, with a little of the street on both sides. */
const bridges = (PLACE.bridges ?? []).flatMap(({ w, line }) => {
  const corners = line.map(([lat, lon]) => toMap(lat, lon))
  const path = corners.slice(1).flatMap(([x, z], i) => {
    const [px, pz] = corners[i]
    const n = Math.max(1, Math.ceil(Math.hypot(x - px, z - pz)))
    return Array.from({ length: n }, (_, k) => [px + ((x - px) * k) / n, pz + ((z - pz) * k) / n])
  }).filter(([x, z]) => Math.abs(x) < HX && Math.abs(z) < HZ)
  const wet = path.map(([x, z]) => toWater[cell(z) * N + cell(x)] < w)
  if (!wet.includes(true)) return []
  return [{ w, path: path.slice(Math.max(0, wet.indexOf(true) - 14), wet.lastIndexOf(true) + 15) }]
})
const onBridge = ([x, z]) => toWater[cell(z) * N + cell(x)] < 3 && bridges.some(({ w, path }) => path.some(([a, b]) => Math.hypot(a - x, b - z) < w / 2 + 1.5))
const height = new Float32Array(N * N).fill(NaN)
const highest = (y, held) => (held === held ? Math.max(y, held) : y)
for (const name of ['Land', 'Urban / Built-up Land', 'Parks & Grass', 'Terrain Forest', 'Terrain Shrub', 'Terrain Barren Ground', 'Terrain Agriculture', 'Sidewalks']) {
  const part = parts[name]
  for (const [a, b, c] of tops(part)) paint(height, part.v[a], part.v[b], part.v[c], highest)
}
// The land is hollow under streets and water, so the ground there comes from its edges.
const hollow = mask('Roads', 'Water')
for (let k = 0; k < N * N; k += 1) if (hollow[k]) height[k] = NaN
// A river has a level surface of its own, above a bed. A narrow drain just lies on the ground.
const spread = (part, t) => { const [p, q, r] = t.map((k) => part.v[k]); return Math.abs((q[0] - p[0]) * (r[2] - p[2]) - (r[0] - p[0]) * (q[2] - p[2])) / 2 }
const river = new Set((parts.Water ? components(parts.Water) : []).map((g) => g.filter((t) => normal(parts.Water, t)[1] > 0.5)).filter((g) => g.reduce((s, t) => s + spread(parts.Water, t), 0) > 20000).flat())
const BED = 2
for (const [a, b, c] of river) paint(height, parts.Water.v[a], parts.Water.v[b], parts.Water.v[c], (y) => y - BED)
const G = 151
const [stepX, stepZ] = [(HX * 2) / (G - 1), (HZ * 2) / (G - 1)]
let field = new Float32Array(G * G)
for (let j = 0; j < G; j += 1) for (let i = 0; i < G; i += 1) {
  for (let reach = 2; ; reach *= 2) {
    const [ci, cj] = [cell(i * stepX - HX), cell(j * stepZ - HZ)]
    const seen = []
    for (let y = Math.max(0, cj - reach); y <= Math.min(N - 1, cj + reach); y += 1) for (let x = Math.max(0, ci - reach); x <= Math.min(N - 1, ci + reach); x += 1) {
      const h = height[y * N + x]
      if (h === h) seen.push(h)
    }
    if (seen.length > 3) { field[j * G + i] = seen.sort((p, q) => p - q)[seen.length >> 1]; break }
  }
}
for (let pass = 0; pass < 3; pass += 1) {
  field = field.map((h, k) => {
    const [i, j] = [k % G, Math.floor(k / G)]
    let [sum, n] = [h * 2, 2]
    for (const [di, dj] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) if (i + di >= 0 && i + di < G && j + dj >= 0 && j + dj < G) { sum += field[(j + dj) * G + i + di]; n += 1 }
    return sum / n
  })
}
const low = field.reduce((a, b) => Math.min(a, b))
// One byte per height. A step of 10 cm fits 25 m of relief, more relief gets a larger step.
const unit = Math.max(0.1, Math.ceil(((field.reduce((a, b) => Math.max(a, b)) - low) / 255) * 100) / 100)
const quantised = Uint8Array.from(field, (h) => Math.round((h - low) / unit))
const groundAt = (x, z) => {
  const [u, w] = [(x + HX) / stepX, (z + HZ) / stepZ].map((m) => Math.min(G - 1.001, Math.max(0, m)))
  const [i, j] = [Math.floor(u), Math.floor(w)]
  const at = (a, b) => quantised[b * G + a] * unit
  const [s, t] = [u - i, w - j]
  return (at(i, j) * (1 - s) + at(i + 1, j) * s) * (1 - t) + (at(i, j + 1) * (1 - s) + at(i + 1, j + 1) * s) * t
}

// --- Road centre lines: thin the painted roads to one cell, then follow the lines ---------------
function thin(source) {
  const g = Uint8Array.from(source)
  for (let i = 0; i < N; i += 1) g[i] = g[(N - 1) * N + i] = g[i * N] = g[i * N + N - 1] = 0
  const around = [-N, -N + 1, 1, N + 1, N, N - 1, -1, -N - 1]
  for (let changed = true; changed;) {
    changed = false
    for (const phase of [0, 1]) {
      const drop = []
      for (let k = N; k < N * N - N; k += 1) {
        if (!g[k]) continue
        const p = around.map((o) => g[k + o])
        const count = p.reduce((a, b) => a + b)
        if (count < 2 || count > 6) continue
        let turns = 0
        for (let i = 0; i < 8; i += 1) if (!p[i] && p[(i + 1) % 8]) turns += 1
        if (turns !== 1) continue
        if (phase ? p[0] * p[2] * p[6] || p[0] * p[4] * p[6] : p[0] * p[2] * p[4] || p[2] * p[4] * p[6]) continue
        drop.push(k)
      }
      for (const k of drop) g[k] = 0
      if (drop.length) changed = true
    }
  }
  return g
}
const line = thin(roadMask)
const near8 = [-N, 1, N, -1, -N + 1, N + 1, N - 1, -N - 1]
const linked = (k) => near8.map((o) => k + o).filter((m) => line[m])
const isNode = new Map()
for (let k = 0; k < N * N; k += 1) if (line[k] && linked(k).length !== 2) isNode.set(k, -1)
// Neighbouring junction cells are one junction.
const nodes = []
for (const k of isNode.keys()) {
  if (isNode.get(k) >= 0) continue
  const stack = [k]
  const cells = []
  isNode.set(k, nodes.length)
  while (stack.length) { const c = stack.pop(); cells.push(c); for (const m of linked(c)) if (isNode.get(m) === -1) { isNode.set(m, nodes.length); stack.push(m) } }
  nodes.push([cells.reduce((s, c) => s + (c % N), 0) / cells.length, cells.reduce((s, c) => s + Math.floor(c / N), 0) / cells.length].map((c) => (c + 0.5) * CELL - HALF))
}
const inside = distance(Uint8Array.from(roadMask, (r) => (r ? 0 : 1)))
const toMetres = (k) => [((k % N) + 0.5) * CELL - HALF, (Math.floor(k / N) + 0.5) * CELL - HALF]
let edges = []
const walked = new Set()
for (const [start, a] of isNode) for (const first of linked(start)) {
  if (isNode.has(first) || walked.has(first)) continue
  const path = [first]
  let [before, at] = [start, first]
  for (;;) {
    walked.add(at)
    const next = linked(at).filter((m) => m !== before && !path.includes(m)).sort((p, q) => Number(isNode.has(q)) - Number(isNode.has(p)))[0]
    if (next === undefined) { nodes.push(toMetres(at)); edges.push({ a, b: nodes.length - 1, path }); break }
    if (isNode.has(next)) { edges.push({ a, b: isNode.get(next), path }); break }
    path.push(next); [before, at] = [at, next]
  }
}
const lengthOf = (pts) => pts.slice(1).reduce((s, p, i) => s + Math.hypot(p[0] - pts[i][0], p[1] - pts[i][1]), 0)
edges = edges.map((e) => {
  const widths = e.path.map((k) => inside[k] * 2).sort((p, q) => p - q)
  return { a: e.a, b: e.b, w: widths[widths.length >> 1], p: [nodes[e.a], ...e.path.map(toMetres), nodes[e.b]] }
})
// Thinning leaves false junctions at bends and small forks at corners. Clean the graph up.
const rename = (from, to) => { for (const e of edges) { if (e.a === from) { e.a = to; e.p[0] = nodes[to] } if (e.b === from) { e.b = to; e.p[e.p.length - 1] = nodes[to] } } }
for (let e; (e = edges.find((x) => lengthOf(x.p) < 7 || x.a === x.b));) { edges.splice(edges.indexOf(e), 1); if (e.a !== e.b) rename(e.b, e.a) }
const at = (n) => edges.filter((e) => e.a === n || e.b === n)
for (let e; (e = edges.find((x) => lengthOf(x.p) < Math.max(12, x.w * 1.3) && (at(x.a).length === 1 || at(x.b).length === 1)));) edges.splice(edges.indexOf(e), 1)
for (let n = 0; n < nodes.length; n += 1) {
  const [e, f, more] = at(n)
  if (!f || more || e.a === e.b || f.a === f.b) continue
  const first = e.b === n ? e : { ...e, a: e.b, b: e.a, p: [...e.p].reverse() }
  const second = f.a === n ? f : { ...f, a: f.b, b: f.a, p: [...f.p].reverse() }
  const [l, m] = [lengthOf(e.p), lengthOf(f.p)]
  edges = edges.filter((x) => x !== e && x !== f)
  edges.push({ a: first.a, b: second.b, w: (e.w * l + f.w * m) / (l + m), p: [...first.p, ...second.p.slice(1)] })
}
function simplify(pts, tolerance) {
  if (pts.length < 3) return pts
  const [a, b] = [pts[0], pts.at(-1)]
  const l = Math.hypot(b[0] - a[0], b[1] - a[1])
  let [far, index] = [0, 0]
  pts.forEach((p, i) => {
    const d = l < 1e-6 ? Math.hypot(p[0] - a[0], p[1] - a[1]) : Math.abs((b[0] - a[0]) * (a[1] - p[1]) - (a[0] - p[0]) * (b[1] - a[1])) / l
    if (d > far) { far = d; index = i }
  })
  return far <= tolerance ? [a, b] : [...simplify(pts.slice(0, index + 1), tolerance).slice(0, -1), ...simplify(pts.slice(index), tolerance)]
}
// Cut every road into pieces of about 45 m, the unit that can be highlighted.
const pieces = []
for (const e of edges) {
  const pts = simplify(e.p, 0.9)
  const total = lengthOf(pts)
  const count = Math.max(1, Math.round(total / 45))
  let [piece, room, from] = [[pts[0]], total / count, e.a]
  for (let i = 1; i < pts.length; i += 1) {
    let a = pts[i - 1]
    for (;;) {
      const d = Math.hypot(pts[i][0] - a[0], pts[i][1] - a[1])
      if (d < room + 0.01) { room -= d; break }
      const t = room / d
      a = [a[0] + (pts[i][0] - a[0]) * t, a[1] + (pts[i][1] - a[1]) * t]
      nodes.push(a)
      pieces.push({ a: from, b: nodes.length - 1, w: e.w, p: [...piece, a] })
      piece = [a]; from = nodes.length - 1; room = total / count
    }
    piece.push(pts[i])
  }
  pieces.push({ a: from, b: e.b, w: e.w, p: piece })
}

// --- Buildings: the outline and height of every roof ------------------------------------------
const dm = (m) => Math.round(m * 10)
function loops(part, triangles) {
  const count = new Map()
  for (const t of triangles) for (let i = 0; i < 3; i += 1) {
    const [a, b] = [t[i], t[(i + 1) % 3]]
    if (count.has(`${b},${a}`)) count.delete(`${b},${a}`)
    else count.set(`${a},${b}`, [a, b])
  }
  // Two outlines can touch at a corner, so one corner may start more than one edge.
  const next = new Map()
  for (const [a, b] of count.values()) next.get(a)?.push(b) ?? next.set(a, [b])
  const out = []
  while (next.size) {
    const path = [next.keys().next().value]
    while (path.length) {
      const k = path[path.length - 1]
      const ends = next.get(k)
      if (!ends) { path.pop(); continue }
      const n = ends.pop()
      if (!ends.length) next.delete(k)
      const seen = path.indexOf(n)
      if (seen < 0) { path.push(n); continue }
      // Back at a corner: that part is a ring of its own.
      const ring = path.splice(seen + 1)
      ring.unshift(n)
      if (ring.length > 2) out.push(ring.map((v) => part.v[v]))
    }
  }
  return out
}
const area = (loop) => loop.reduce((s, p, i) => { const q = loop[(i + 1) % loop.length]; return s + p[0] * q[2] - q[0] * p[2] }, 0) / 2
const straight = (loop) => loop.filter((p, i) => {
  const [a, b] = [loop.at(i - 1), loop[(i + 1) % loop.length]]
  return Math.abs((b[0] - a[0]) * (p[2] - a[2]) - (p[0] - a[0]) * (b[2] - a[2])) > 0.05 * Math.hypot(b[0] - a[0], b[2] - a[2])
})
const inRing = (x, z, ring) => ring.reduce((odd, a, i) => { const b = ring[(i + 1) % ring.length]; return (a[2] > z) !== (b[2] > z) && x < ((b[0] - a[0]) * (z - a[2])) / (b[2] - a[2]) + a[0] ? !odd : odd }, false)
const buildings = []
{
  const part = parts.Buildings
  for (const group of components(part)) {
    const levels = new Map()
    for (const t of group) if (normal(part, t)[1] > 0.9) { const y = part.v[t[0]][1].toFixed(2); levels.get(y)?.push(t) ?? levels.set(y, [t]) }
    for (const [y, triangles] of levels) {
      const rings = loops(part, triangles).map(straight).filter((l) => l.length > 2)
      if (!rings.length) continue
      const low2 = Math.min(...group.flat().map((k) => part.v[k][1]))
      // Thin slabs are floor bands of the print. The city draws its own.
      if (y - low2 < 1.4) continue
      // Seen from above, an outline and a courtyard run in opposite directions.
      for (const outer of rings.filter((l) => area(l) < -4)) {
        const [cx, cz] = [0, 2].map((k) => outer.reduce((s, p) => s + p[k], 0) / outer.length)
        const h = y - low - groundAt(cx, cz)
        if (h < 1.8) continue
        const yards = rings.filter((l) => area(l) > 4 && inRing((l[0][0] + l[1][0] + l[2][0]) / 3, (l[0][2] + l[1][2] + l[2][2]) / 3, outer))
        buildings.push({ h: dm(h), p: [outer, ...yards].map((l) => l.flatMap((p) => [dm(p[0]), dm(p[2])])) })
      }
    }
  }
}

// --- The shrine and its enclosure ---------------------------------------------------------------
const holy = parts['Landmark - Hazur Sahib']
const holyMask = mask('Landmark - Hazur Sahib')
const holyParts = holy ? components(holy) : []
const plinth = holyParts.map((g) => ({ g, size: Math.abs(loops(holy, g.filter((t) => normal(holy, t)[1] > 0.9)).map(area).sort((a, b) => Math.abs(b) - Math.abs(a))[0] ?? 0) })).sort((a, b) => b.size - a.size)[0]?.g
const enclosure = !plinth ? [] : loops(holy, plinth.filter((t) => normal(holy, t)[1] > 0.9)).sort((a, b) => Math.abs(area(b)) - Math.abs(area(a))).map(straight)

// --- Places for illustrative trees: open ground away from roads and walls -----------------------
const built = mask('Buildings')
const solid = distance(Uint8Array.from(built, (b, i) => (b || holyMask[i] ? 1 : 0)))
const paved = distance(mask('Roads', 'Sidewalks', 'Paths & Trails', 'Water'))
const [forest, shrub, open] = [mask('Terrain Forest'), mask('Terrain Shrub'), mask('Terrain Barren Ground', 'Terrain Agriculture')]
let seed = 7
const random = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647 }
const trees = []
const TREE_GAP = PLACE.treeGap ?? 7.5
for (let z = -HZ + 5; z < HZ - 4; z += TREE_GAP) for (let x = -HX + 5; x < HX - 4; x += TREE_GAP) {
  const [px, pz] = [x + (random() - 0.5) * (TREE_GAP - 1.5), z + (random() - 0.5) * (TREE_GAP - 1.5)]
  const k = cell(pz) * N + cell(px)
  const court = enclosure[1] && inRing(px, pz, enclosure[1])
  const chance = forest[k] ? 0.85 : shrub[k] ? 0.35 : open[k] ? 0.05 : court ? (Math.hypot(px - 25, pz - 37) < 32 ? 0 : 0.1) : paved[k] < 5 ? 0.6 : 0.22
  if (solid[k] > 2.6 && paved[k] > 1.1 && random() < chance) trees.push(dm(px), dm(pz))
}

const ids = new Map()
const id2 = (n) => { if (!ids.has(n)) ids.set(n, ids.size); return ids.get(n) }
/** The outlines of a kind of ground, for the painted surface. */
const outlines = (name) => (parts[name] ? loops(parts[name], tops(parts[name])).map(straight).filter((l) => l.length > 2 && Math.abs(area(l)) > 8).map((l) => simplify([...l, l[0]].map((p) => [p[0], p[2]]), 0.8).slice(0, -1).flatMap(([x, z]) => [dm(x), dm(z)])) : [])
writeFileSync(LAYOUT, JSON.stringify({
  id, name: PLACE.name, bbox: [west, south, east, north], half: [dm(HX), dm(HZ)],
  ground: { n: G, ...(unit > 0.1 && { unit }), heights: Buffer.from(quantised).toString('base64') },
  roads: pieces.map((r) => ({ a: id2(r.a), b: id2(r.b), w: dm(r.w), p: r.p.flatMap(([x, z]) => [dm(x), dm(z)]) })),
  buildings: buildings.map((b) => (PLACE.quiet?.(b.p[0][0] / 10, b.p[0][1] / 10) ? { ...b, quiet: true } : b)),
  enclosure: enclosure.map((l) => l.flatMap((p) => [dm(p[0]), dm(p[2])])), trees,
  water: outlines('Water'),
  ...(bridges.length && { bridges: bridges.map(({ w, path }) => ({ w: dm(w), p: simplify(path, 0.3).flatMap(([x, z]) => [dm(x), dm(z)]) })) }),
  land: { forest: outlines('Terrain Forest'), shrub: outlines('Terrain Shrub'), dry: outlines('Terrain Barren Ground'), farm: outlines('Terrain Agriculture') },
  labels: PLACE.labels.map(([name, lat, lon]) => { const [x, z] = toMap(lat, lon); return { name, x: dm(x), z: dm(z) } }),
  ...(PLACE.named && { named: PLACE.named.map(([name, lat, lon]) => { const [x, z] = toMap(lat, lon); return { name, x: dm(x), z: dm(z) } }) }),
}))

// --- GLB: surfaces draped on the terrain, and the coloured shrine --------------------------------
/** glTF stores vertex colours as linear values. */
const linear = (c) => new THREE.Color().setRGB(c[0] / 255, c[1] / 255, c[2] / 255, THREE.SRGBColorSpace).toArray().map((v) => Math.round(v * 255))
function mesh(name, positions, colors, crease) {
  let g = new THREE.BufferGeometry()
  g.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3))
  if (colors) g.setAttribute('color', new THREE.BufferAttribute(Uint8Array.from(colors), 4, true))
  if (crease) g = toCreasedNormals(g, crease)
  else g.computeVertexNormals()
  const n = g.attributes.normal
  g.setAttribute('normal', new THREE.BufferAttribute(Int8Array.from(n.array, (v) => Math.round(v * 127)), 3, true))
  g = mergeVertices(g, 0.001)
  const m = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ name, vertexColors: Boolean(colors) }))
  m.name = name
  return m
}
const save = async (file, meshes) => {
  const scene = new THREE.Scene()
  scene.add(...meshes)
  const data = Buffer.from(await new GLTFExporter().parseAsync(scene, { binary: true }))
  writeFileSync(new URL(file, OUT), data)
  console.log(file, `${(data.length / 1024).toFixed(0)} KB`)
}
/** Splits long triangles, so a street follows the terrain instead of cutting through it. */
function fine([p, q, r], limit = 4.5) {
  const sides = [[p, q, r], [q, r, p], [r, p, q]].map(([a, b, c]) => ({ a, b, c, d: Math.hypot(a[0] - b[0], a[1] - b[1]) })).sort((s, t) => t.d - s.d)
  const { a, b, c, d } = sides[0]
  if (d <= limit) return [p, q, r]
  const m = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]
  return [...fine([a, m, c], limit), ...fine([m, b, c], limit)]
}
const LIFT = { Sidewalks: 0.2, Roads: 0.14, 'Paths & Trails': 0.17, 'Parks & Grass': 0.1, Water: 0.08 }
/** Coarser terrain needs more room between the ground and the streets on it. */
const CLEAR = stepX > 6 ? 0.2 : 0
const layers3d = Object.entries(LIFT).filter(([name]) => tops(parts[name]).length).map(([name, lift]) => mesh(
  name.split(' ')[0].toLowerCase(),
  tops(parts[name]).filter((t) => !river.has(t)).flatMap((t) => fine(t.map((k) => [parts[name].v[k][0], parts[name].v[k][2]]), Math.max(4.5, stepX)))
    // The city draws the deck of a bridge itself.
    .filter((_, i, all) => name !== 'Roads' || !bridges.length || !onBridge([0, 1].map((k) => all.slice(i - (i % 3), i - (i % 3) + 3).reduce((sum, p) => sum + p[k], 0) / 3)))
    .flatMap(([x, z]) => [x, groundAt(x, z) + lift + CLEAR, z]),
))
if (river.size) layers3d.push(mesh('water', [...river].flatMap((t) => t.flatMap((k) => { const [x, y, z] = parts.Water.v[k]; return [x, y - low + 0.2, z] }))))
await save(`${id}_ground.glb`, layers3d)

const MARBLE = [246, 241, 230]
const CREAM = [233, 205, 158]
const TRIM = [250, 243, 228]
const ROOF = [205, 172, 134]
const GOLD = [240, 172, 36]
const SHADE = [74, 104, 122]
const SAFFRON = [245, 124, 10]
const stats = []
const layers = { matte: [[], []], metal: [[], []] }
for (const group of holyParts) {
  const pts = group.flat().map((k) => holy.v[k])
  const [min, max] = [Math.min, Math.max].map((fn) => [0, 1, 2].map((i) => pts.reduce((m, p) => fn(m, p[i]), pts[0][i])))
  const size = max.map((v, i) => v - min[i])
  const mid = max.map((v, i) => (v + min[i]) / 2)
  const curved = group.filter((t) => { const n = Math.abs(normal(holy, t)[1]); return n > 0.12 && n < 0.95 }).length / group.length
  stats.push({ mid: mid.map((v) => +v.toFixed(1)), size: size.map((v) => +v.toFixed(2)), curved: +curved.toFixed(2), n: group.length, bottom: +(min[1] - low - groundAt(mid[0], mid[2])).toFixed(1) })
  const shrine = Math.hypot(mid[0] - 25, mid[2] - 37) < 25
  const pole = Math.hypot(mid[0] - 14, mid[2] - 35.5) < 1.2
  const opening = !shrine && size[1] > 1.5 && size[1] < 2.7 && Math.max(size[0], size[2]) < 7
  const gold = !pole && curved > 0.45 && size[0] < 14
  for (const t of group) {
    const n = normal(holy, t)
    const c = pole ? SAFFRON : gold ? GOLD : opening && Math.abs(n[1]) < 0.5 ? SHADE : size[1] < 0.8 || (size[0] < 2 && size[2] < 2) ? TRIM : n[1] > 0.9 ? ROOF : shrine ? MARBLE : CREAM
    const [p, q] = layers[gold ? 'metal' : 'matte']
    const lift = (y) => y - low
    for (const k of t) { const [x, y, z] = holy.v[k]; p.push(x, lift(y), z); q.push(...linear(c), 255) }
  }
}
if (holyParts.length) await save('hazur_sahib.glb', Object.entries(layers).filter(([, [p]]) => p.length).map(([name, [p, c]]) => mesh(name, p, c, name === 'metal' ? 0.75 : 0)))
const credits = project ? decode(files['MiniSkyline-Attribution.txt']) : decode(files['Metadata/miniskylines_attribution.txt'])
const sources = project ? JSON.parse(decode(files['MiniSkyline-Sources.json'])) : recordOf(files)
writeFileSync(new URL(`${id}-CREDITS.txt`, OUT), `Changed by LokSuno: ${project ? 'tiles joined, bridges lifted off the water, ' : ''}recoloured, terrain resampled, building outlines redrawn with illustrative walls, windows, trees and street objects.\n\n${credits}`)
writeFileSync(new URL(`${id}-sources.json`, OUT), JSON.stringify(sources))
console.log({ low, relief: Math.max(...quantised) * unit, bridges: bridges.map((b) => b.path.length), roads: pieces.length, buildings: buildings.length, trees: trees.length / 2, enclosure: enclosure.map((l) => [l.length, Math.round(area(l))]) })
if (process.env.STATS) writeFileSync(process.env.STATS, JSON.stringify(stats))
