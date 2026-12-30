import * as THREE from 'three'
import type { Building, CityMap, Point } from './cityMap'

/**
 * Turns the real building outlines of the area into walls, roofs and shop fronts. Outlines and
 * heights are recorded. Colours, windows, shops and roof objects are illustrative.
 */
type Facade = 'home' | 'flats' | 'office' | 'shop' | 'door' | 'plain'
const FACADES: Facade[] = ['home', 'flats', 'office', 'shop', 'door', 'plain']
/** A map with more buildings than this draws the distant ones without small parts. */
const MANY = 1500
const GROUND_FLOOR = 3.4
const BAY = 3.2

const WALLS = ['#f4e8d2', '#f7f3ea', '#ecca86', '#f2c39d', '#ecb3ab', '#b5d5ea', '#bfdfc0', '#d8c6e6', '#f6df8a', '#dd9270', '#e4e2da', '#a9d3cf', '#f4e8d2', '#f7f3ea'].map((c) => new THREE.Color(c))
const ROOFS = ['#d2cabd', '#c6bdae', '#ddd7cb', '#c0967c', '#ebe7de', '#a9bdb6', '#cfc4b4'].map((c) => new THREE.Color(c))
const SHEETS = ['#7f9fb8', '#9aa7ae', '#b4704f', '#6f9a86'].map((c) => new THREE.Color(c))
const AWNINGS = ['#d8443c', '#2f7fb5', '#f0a62c', '#3c9a5f', '#8a4fa3', '#e8702a', '#1f8a8a'].map((c) => new THREE.Color(c))
const WHITE = new THREE.Color('#ffffff')
const TANK = new THREE.Color('#2d3338')
const TANK_BLUE = new THREE.Color('#2f7fb5')
const SOLAR = new THREE.Color('#1f3a5f')
const LEDGE = new THREE.Color('#f3efe6')

class Surface {
  position: number[] = []
  normal: number[] = []
  uv: number[] = []
  color: number[] = []

  quad(corners: THREE.Vector3Like[], n: [number, number, number], c: THREE.Color, uv: [number, number, number, number] = [0, 0, 0, 0]) {
    const [u0, v0, u1, v1] = uv
    const at: [number, number][] = [[u0, v0], [u1, v0], [u1, v1], [u0, v1]]
    for (const i of [0, 1, 2, 0, 2, 3]) {
      this.position.push(corners[i].x, corners[i].y, corners[i].z)
      this.normal.push(...n)
      this.uv.push(...at[i])
      this.color.push(c.r, c.g, c.b)
    }
  }

  /** A box standing on `y`, turned by `angle`. The floor is left out because it is never seen. */
  box(x: number, y: number, z: number, w: number, h: number, d: number, angle: number, c: THREE.Color, top = c) {
    const [cos, sin] = [Math.cos(angle), Math.sin(angle)]
    const p = (sx: number, sz: number, py: number) => ({ x: x + (sx * w * cos - sz * d * sin) / 2, y: py, z: z + (sx * w * sin + sz * d * cos) / 2 })
    const ring: [number, number][] = [[-1, 1], [1, 1], [1, -1], [-1, -1]]
    ring.forEach(([ax, az], i) => {
      const [bx, bz] = ring[(i + 1) % 4]
      const [mx, mz] = [(ax + bx) / 2, (az + bz) / 2]
      this.quad([p(ax, az, y), p(bx, bz, y), p(bx, bz, y + h), p(ax, az, y + h)], [mx * cos - mz * sin, 0, mx * sin + mz * cos], c)
    })
    this.quad(ring.map(([sx, sz]) => p(sx, sz, y + h)), [0, 1, 0], top)
  }

  geometry() {
    const g = new THREE.BufferGeometry()
    g.setAttribute('position', new THREE.Float32BufferAttribute(this.position, 3))
    g.setAttribute('normal', new THREE.Float32BufferAttribute(this.normal, 3))
    g.setAttribute('uv', new THREE.Float32BufferAttribute(this.uv, 2))
    g.setAttribute('color', new THREE.Float32BufferAttribute(this.color, 3))
    return g
  }
}

const pickFrom = <T,>(list: T[], n: number) => list[Math.abs(Math.floor(n)) % list.length]

function addBuilding(b: Building, index: number, { groundAt, nearestRoad }: CityMap, out: Record<Facade, Surface>, detailed: boolean) {
  const seed = (index * 2654435761) >>> 0
  const small = b.area < 26 || b.h < 3.3
  const style: Facade = b.area > 320 && b.h > 8 ? 'office' : b.h > 10.5 ? 'flats' : 'home'
  const wall = style === 'office' ? pickFrom([WHITE, WALLS[0], WALLS[10], WALLS[5]], seed >>> 3) : pickFrom(WALLS, seed >>> 5)
  const floor = groundAt(b.x, b.z)
  const roofY = floor + b.h
  const lowerTop = small ? roofY : Math.min(roofY, floor + GROUND_FLOOR)
  const levels = small ? 0 : Math.max(0, Math.round((roofY - lowerTop) / 3.1))
  const parapet = small || !detailed ? 0 : 0.8
  const base = Math.min(...b.rings[0].map((p) => groundAt(p.x, p.z))) - 0.6
  const at = (p: Point, y: number) => ({ x: p.x, y, z: p.z })

  for (const ring of b.rings) ring.forEach((a, i) => {
    const c = ring[(i + 1) % ring.length]
    const length = Math.hypot(c.x - a.x, c.z - a.z)
    if (length < 0.2) return
    const n: [number, number, number] = [-(c.z - a.z) / length, 0, (c.x - a.x) / length]
    const bays = Math.max(1, Math.round(length / BAY))
    const middle = { x: (a.x + c.x) / 2, z: (a.z + c.z) / 2 }
    const road = nearestRoad(middle)
    const faces = (road.x - middle.x) * n[0] + (road.z - middle.z) * n[2] > 0
    const shop = !b.quiet && !small && faces && length > 2.4 && road.distance < road.road.w / 2 + 8
    const lower: Facade = length < 1.8 ? 'plain' : shop ? 'shop' : 'door'
    const v0 = (base - floor) / GROUND_FLOOR
    out[lower].quad([at(a, base), at(c, base), at(c, lowerTop), at(a, lowerTop)], n, shop ? WHITE : wall, [0, v0, bays / 2, (lowerTop - floor) / GROUND_FLOOR])
    if (levels) out[length < 1.8 ? 'plain' : style].quad([at(a, lowerTop), at(c, lowerTop), at(c, roofY), at(a, roofY)], n, wall, [0, 0, bays / 2, levels / 2])
    const upper = levels || small ? roofY : lowerTop
    if (upper < roofY) out.plain.quad([at(a, upper), at(c, upper), at(c, roofY), at(a, roofY)], n, wall)
    if (parapet) {
      out.plain.quad([at(a, roofY), at(c, roofY), at(c, roofY + parapet), at(a, roofY + parapet)], n, wall)
      out.plain.quad([at(c, roofY - 0.05), at(a, roofY - 0.05), at(a, roofY + parapet), at(c, roofY + parapet)], [-n[0], 0, -n[2]], wall)
    }
    const push = (p: Point, y: number, d: number) => ({ x: p.x + n[0] * d, y, z: p.z + n[2] * d })
    if (shop && detailed) {
      for (let k = 0; k < bays; k += 1) {
        const along = (t: number) => ({ x: a.x + (c.x - a.x) * t, z: a.z + (c.z - a.z) * t })
        const [p, q] = [along((k + 0.04) / bays), along((k + 0.96) / bays)]
        out.plain.quad([push(p, floor + 2.35, 1.35), push(q, floor + 2.35, 1.35), push(q, floor + 2.85, 0.02), push(p, floor + 2.85, 0.02)], [n[0] * 0.4, 0.9, n[2] * 0.4], pickFrom(AWNINGS, (seed >>> 4) + k * 3))
      }
    }
    // A slab edge at every floor of a larger building gives the walls real depth.
    if (detailed && b.area > 55 && length > 3) for (let k = 0; k <= levels; k += 1) {
      const y = lowerTop + ((roofY - lowerTop) * k) / Math.max(1, levels)
      out.plain.quad([push(a, y - 0.18, 0.32), push(c, y - 0.18, 0.32), push(c, y, 0.32), push(a, y, 0.32)], n, LEDGE)
      out.plain.quad([push(a, y, 0.32), push(c, y, 0.32), at(c, y), at(a, y)], [0, 1, 0], LEDGE)
      out.plain.quad([at(a, y - 0.18), at(c, y - 0.18), push(c, y - 0.18, 0.32), push(a, y - 0.18, 0.32)], [0, -1, 0], LEDGE)
    }
  })

  const roof = small ? pickFrom(SHEETS, seed >>> 7) : pickFrom(ROOFS, seed >>> 7)
  const flat = b.rings.map((r) => r.map((p) => new THREE.Vector2(p.x, p.z)))
  const all = flat.flat()
  for (const t of THREE.ShapeUtils.triangulateShape(flat[0], flat.slice(1))) {
    const [p, q, r] = t.map((k) => all[k])
    const order = (q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x) < 0 ? [p, q, r] : [p, r, q]
    for (const v of order) {
      out.plain.position.push(v.x, roofY, v.y)
      out.plain.normal.push(0, 1, 0)
      out.plain.uv.push(0, 0)
      out.plain.color.push(roof.r, roof.g, roof.b)
    }
  }
  if (small || !detailed) return
  const [p0, p1] = b.rings[0]
  const angle = Math.atan2(p1.z - p0.z, p1.x - p0.x)
  // Roof objects stand between a corner and the middle, so they stay inside most outlines.
  const inside = (k: number, t: number) => { const p = b.rings[0][k % b.rings[0].length]; return { x: b.x + (p.x - b.x) * t, z: b.z + (p.z - b.z) * t } }
  if (b.area > 48 && b.h > 5.5 && b.rings.length === 1) {
    const s = inside(seed >>> 9, 0.45)
    out.plain.box(s.x, roofY, s.z, 2.8, 2.3, 3.4, angle, wall, roof)
    const w = inside((seed >>> 9) + 2, 0.5)
    out.plain.box(w.x, roofY, w.z, 1.5, 0.5, 1.5, angle, LEDGE)
    out.plain.box(w.x, roofY + 0.5, w.z, 1.15, 1.25, 1.15, angle + 0.4, seed % 3 ? TANK : TANK_BLUE)
    if (b.area > 150 && seed % 5 < 2) for (let k = 0; k < 3; k += 1) {
      const m = inside((seed >>> 9) + 1, 0.28 + k * 0.16)
      out.plain.box(m.x, roofY + 0.35, m.z, 3.2, 0.12, 1.5, angle, SOLAR)
    }
  }
}

/** The buildings in tiles, so tiles outside the view are not drawn. `build` makes the walls and roofs of one tile. */
export function buildingTiles(map: CityMap) {
  const many = map.buildings.length > MANY
  const across = many ? Math.round((map.half.x * 2) / 250) : 4
  const tiles = new Map<string, { x: number; z: number; members: number[] }>()
  map.buildings.forEach((b, i) => {
    const [x, z] = [b.x / map.half.x, b.z / map.half.z].map((v) => Math.min(across - 1, Math.max(0, Math.floor(((v + 1) / 2) * across))))
    const held = tiles.get(`${x},${z}`)
    if (held) held.members.push(i)
    else tiles.set(`${x},${z}`, { x: (((x + 0.5) / across) * 2 - 1) * map.half.x, z: (((z + 0.5) / across) * 2 - 1) * map.half.z, members: [i] })
  })
  return {
    many,
    tiles: [...tiles.values()].map(({ x, z, members }) => ({
      x, z,
      build(detailed: boolean) {
        const surfaces = Object.fromEntries(FACADES.map((f) => [f, new Surface()])) as Record<Facade, Surface>
        for (const i of members) addBuilding(map.buildings[i], i, map, surfaces, detailed)
        return FACADES.flatMap((facade) => (surfaces[facade].position.length ? [{ facade, geometry: surfaces[facade].geometry() }] : []))
      },
    })),
  }
}

function canvas(size: number, draw: (g: CanvasRenderingContext2D) => void, repeat: boolean) {
  const el = document.createElement('canvas')
  el.width = size
  el.height = size
  const g = el.getContext('2d')
  if (g) draw(g)
  const texture = new THREE.CanvasTexture(el)
  texture.colorSpace = THREE.SRGBColorSpace
  texture.anisotropy = 8
  if (repeat) texture.wrapS = texture.wrapT = THREE.RepeatWrapping
  return texture
}

/** Two bays wide. Upper floors repeat every two floors, the ground floor is one floor high. */
export function facadeTexture(facade: Facade) {
  if (facade === 'plain') return null
  const S = 512
  const texture = canvas(S, (g) => {
    const rect = (c: string, x: number, y: number, w: number, h: number) => { g.fillStyle = c; g.fillRect(x, y, w, h) }
    const window = (x: number, y: number, w: number, h: number, frame: string) => {
      rect('rgba(60,50,40,0.28)', x - 6, y - 4, w + 16, h + 16)
      rect(frame, x - 6, y - 6, w + 12, h + 12)
      const glass = g.createLinearGradient(x, y, x + w, y + h)
      glass.addColorStop(0, '#6f97ae'); glass.addColorStop(0.5, '#3d5c70'); glass.addColorStop(1, '#2c4353')
      g.fillStyle = glass
      g.fillRect(x, y, w, h)
      rect(frame, x + w / 2 - 3, y, 6, h)
      rect(frame, x, y + h * 0.36, w, 5)
      rect('#fbf8f1', x - 16, y - 26, w + 32, 12)
      rect('rgba(50,40,30,0.3)', x - 12, y - 14, w + 24, 8)
      rect('#e9e2d4', x - 10, y + h + 6, w + 20, 9)
    }
    rect('#ffffff', 0, 0, S, S)
    for (let i = 0; i < 260; i += 1) rect(`rgba(110,90,60,${0.02 + (i % 5) * 0.006})`, (i * 97) % S, (i * 151) % S, 30 + (i % 40), 6 + (i % 22))
    if (facade === 'home' || facade === 'flats') {
      for (const row of [0, 1]) for (const bay of [0, 1]) {
        const [x, y] = [bay * 256, row * 256]
        if (facade === 'flats' && bay) {
          rect('#7d6a58', x + 42, y + 48, 172, 176)
          window(x + 78, y + 66, 96, 134, '#f4efe4')
          rect('#fbf8f1', x + 26, y + 206, 204, 16)
          for (let k = 0; k <= 12; k += 1) rect('#5a6a74', x + 32 + k * 16, y + 152, 5, 56)
          rect('#5a6a74', x + 28, y + 148, 202, 7)
        } else window(x + 74, y + 74, 108, 112, bay === row ? '#8a5a3a' : '#f4efe4')
        rect('rgba(90,75,55,0.18)', x, y + 250, 256, 6)
      }
    } else if (facade === 'office') {
      for (const row of [0, 1]) {
        const glass = g.createLinearGradient(0, row * 256 + 60, S, row * 256 + 200)
        glass.addColorStop(0, '#7fb0cc'); glass.addColorStop(0.4, '#476f88'); glass.addColorStop(1, '#5f93ad')
        g.fillStyle = glass
        g.fillRect(0, row * 256 + 62, S, 132)
        for (let k = 0; k <= 8; k += 1) rect('#f2f2ee', k * 64 - 4, row * 256 + 62, 8, 132)
        rect('#f2f2ee', 0, row * 256 + 118, S, 6)
        rect('rgba(50,50,60,0.25)', 0, row * 256 + 194, S, 9)
      }
    } else if (facade === 'shop') {
      rect('#d9d2c4', 0, 0, S, S)
      const signs = [['#c8352f', '#ffe9a8'], ['#1f6fa8', '#ffffff']]
      for (const bay of [0, 1]) {
        const x = bay * 256
        rect(signs[bay][0], x + 8, 20, 240, 74)
        for (let k = 0; k < 7; k += 1) rect(signs[bay][1], x + 34 + k * 27, 44, 17, 26)
        if (bay) {
          for (let k = 0; k < 22; k += 1) rect(k % 2 ? '#8fa1ab' : '#a9b8c0', x + 20, 118 + k * 17, 216, 17)
        } else {
          rect('#3a2f28', x + 20, 118, 216, 372)
          for (let r = 0; r < 4; r += 1) for (let k = 0; k < 8; k += 1) rect(['#e0a13a', '#c9584a', '#5b9a6b', '#e9e2d0', '#4f86b0'][(k * 3 + r) % 5], x + 30 + k * 25, 146 + r * 66, 19, 40)
          rect('#8a6a4f', x + 20, 420, 216, 70)
        }
        rect('#f4efe4', x, 110, 14, 402)
      }
      rect('#9d968a', 0, 490, S, 22)
    } else {
      window(70, 190, 112, 124, '#8a5a3a')
      rect('#e9e2d4', 318, 168, 132, 330)
      rect('#7a4a2e', 330, 182, 108, 316)
      rect('#5f371f', 380, 182, 7, 316)
      rect('#d8b04a', 392, 340, 9, 16)
      rect('#fbf8f1', 300, 146, 168, 14)
      rect('rgba(110,85,60,0.35)', 0, 452, 318, 60)
      rect('#b8ab98', 300, 498, 168, 14)
    }
  }, true)
  if (facade === 'shop' || facade === 'door') texture.wrapT = THREE.ClampToEdgeWrapping
  return texture
}

const LAND = { dry: '#cdb48a', farm: '#d3c26c', shrub: '#a9bd72', forest: '#7fae68' } as const

/** The colours of the open ground: land use from the map, marble inside the enclosure, green under trees. */
export function groundTexture(map: CityMap) {
  const [w, h] = [map.half.x * 2, map.half.z * 2]
  const S = w > 1000 ? 4096 : 2048
  return canvas(S, (g) => {
    // Everything below is drawn in metres. The picture is stretched to the shape of the map.
    g.setTransform(S / w, 0, 0, S / h, S / 2, S / 2)
    const trace = (ring: Point[]) => { ring.forEach((p, i) => (i ? g.lineTo(p.x, p.z) : g.moveTo(p.x, p.z))); g.closePath() }
    g.fillStyle = '#d8ccb2'
    g.fillRect(-w / 2, -h / 2, w, h)
    // Soft edges look like land. A browser without canvas filters draws plain edges.
    g.filter = 'blur(5px)'
    for (const kind of ['dry', 'farm', 'shrub', 'forest'] as const) {
      g.fillStyle = LAND[kind]
      g.beginPath()
      map.land[kind].forEach(trace)
      g.fill('evenodd')
    }
    g.filter = 'none'
    // Furrows on farmland.
    g.save()
    g.beginPath()
    map.land.farm.forEach(trace)
    g.clip('evenodd')
    g.strokeStyle = 'rgba(140,120,50,0.35)'
    g.lineWidth = 0.7
    for (let m = -w; m < w; m += 2.6) { g.beginPath(); g.moveTo(m, -h / 2); g.lineTo(m + h * 0.35, h / 2); g.stroke() }
    g.restore()
    for (let i = 0; i < 5200; i += 1) {
      const [x, z, r] = [((i * 7919) % 2048) / 2048 * w - w / 2, ((i * 6101) % 2048) / 2048 * h - h / 2, 0.6 + (i % 23) * 0.12]
      g.fillStyle = ['rgba(190,172,134,0.2)', 'rgba(232,222,198,0.12)', 'rgba(158,172,118,0.16)', 'rgba(150,130,100,0.14)'][i % 4]
      g.beginPath(); g.ellipse(x, z, r, r * 0.7, i, 0, 7); g.fill()
    }
    for (const t of map.trees) {
      const shade = g.createRadialGradient(t.x, t.z, 0, t.x, t.z, 8)
      shade.addColorStop(0, 'rgba(112,152,78,0.62)'); shade.addColorStop(1, 'rgba(128,160,90,0)')
      g.fillStyle = shade
      g.fillRect(t.x - 8, t.z - 8, 16, 16)
    }
    // Green banks along the water.
    g.strokeStyle = '#86a45e'; g.lineWidth = 7; g.lineJoin = 'round'
    for (const ring of map.water) { g.beginPath(); trace(ring); g.stroke() }
    const [outer, inner] = map.enclosure
    if (outer && inner) {
      // A paved apron around the enclosure, then marble with joints inside it.
      g.beginPath(); trace(outer); g.strokeStyle = '#e6ddcb'; g.lineWidth = 16; g.stroke()
      g.save()
      g.beginPath(); trace(inner); g.fillStyle = '#efe9dc'; g.fill(); g.clip()
      g.strokeStyle = 'rgba(176,160,130,0.4)'; g.lineWidth = 0.3
      for (let m = -w; m < w; m += 5) { g.beginPath(); g.moveTo(m - 80, -h / 2); g.lineTo(m + 80, h / 2); g.moveTo(-w / 2, m + 80); g.lineTo(w / 2, m - 80); g.stroke() }
      for (const t of map.trees) { g.fillStyle = 'rgba(116,160,84,0.75)'; g.beginPath(); g.arc(t.x, t.z, 3.2, 0, 7); g.fill() }
      g.restore()
    }
    // Soft contact shade around every wall.
    g.shadowColor = 'rgba(70,55,35,0.75)'; g.shadowBlur = 9; g.fillStyle = '#b9a98c'
    // One path for all of them: a blurred shade for each building takes seconds on a large map.
    g.beginPath(); for (const b of map.buildings) trace(b.rings[0]); g.fill()
  }, false)
}
