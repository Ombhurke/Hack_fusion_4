import gsap from 'gsap'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import { buildingTiles, facadeTexture, groundTexture } from './cityBuildings'
import { alongRoad, insideRing, type CityMap, type Point, type Road } from './cityMap'
import { surroundings } from './surroundings'
import { INFRA_COLORS, INFRA_LABELS, type EventVisual, type InfraKind, type PlacedCase, type PlacedDepartment } from './cityModel'

export type Pick =
  | { kind: 'grievance'; id: string }
  | { kind: 'contractor'; id: string }
  | { kind: 'department'; id: string }
  | { kind: 'asset'; infra: InfraKind | 'building' | 'vehicle'; id: string; label: string }

export interface CityLayers {
  routes: boolean
  communications: boolean
  underground: boolean
  power: boolean
  labels: boolean
}

export interface CityState {
  placed: PlacedCase[]
  /** Issues beside the model. The street map is drawn around it for them. */
  outside: Point[]
  departments: PlacedDepartment[]
  /** Cases with recorded work in progress. Only these show a crew. */
  crews: Set<string>
  selectedId: string | null
  layers: CityLayers
}

interface Placement { model: string; x: number; z: number; y?: number; rot?: number; scale?: number; pick?: Pick }
type Parts = { geometry: THREE.BufferGeometry; material: string }[]

const MODELS = [
  'streetlight', 'tree', 'tree_far', 'fallen_tree', 'pickup', 'bucket_truck', 'tanker', 'garbage_truck', 'excavator', 'van',
  'car', 'worker', 'officer', 'citizen', 'cow', 'bins', 'barricade', 'cone', 'pipe_works', 'pothole', 'drain',
]
const SHRINE_LABEL = 'Takht Sachkhand Sri Hazur Sahib'
const OVERVIEW = { position: new THREE.Vector3(240, 305, 420), target: new THREE.Vector3(0, 0, 30) }
/** The whole of a large map, seen from the south. */
const LARGE_OVERVIEW = { position: new THREE.Vector3(260, 1330, 1720), target: new THREE.Vector3(40, 0, 90) }
const NEAR_DETAIL = 210

/** Slight tints, so parked cars do not look copied. */
const CAR_TINTS = [0xffffff, 0xffd9d2, 0xd6e6f5, 0xf4ecd0, 0xd9e8da].map((c) => new THREE.Color(c))

// Geometry is parsed once per page load and shared by every mount of the city.
const library = new Map<string, Promise<Parts>>()

/** The street objects, and the streets of one map. The shrine belongs to its own map only. */
async function loadLibrary(map: CityMap) {
  const loader = new GLTFLoader()
  const read = async (name: string) => {
    const gltf = await loader.loadAsync(`${import.meta.env.BASE_URL}city/${name}.glb`)
    const parts: Parts = []
    gltf.scene.traverse((node) => {
      if (!(node instanceof THREE.Mesh)) return
      const material = node.material as THREE.MeshStandardMaterial
      parts.push({ geometry: node.geometry as THREE.BufferGeometry, material: material.name || node.name })
      material.dispose()
    })
    return parts
  }
  const names = [...MODELS, `${map.id}_ground`, ...(map.enclosure.length ? ['hazur_sahib'] : [])]
  return new Map(await Promise.all(names.map(async (name) => {
    const held = library.get(name) ?? read(name)
    library.set(name, held)
    held.catch(() => library.delete(name))
    return [name, await held] as const
  })))
}

/** Which props and crew stand at a site, by the infrastructure of the complaint. */
const SITE_PROPS: Record<InfraKind, { problem?: string; vehicle: string }> = {
  water: { problem: 'pipe_works', vehicle: 'tanker' },
  road: { problem: 'pothole', vehicle: 'excavator' },
  streetlight: { vehicle: 'bucket_truck' },
  drainage: { problem: 'drain', vehicle: 'excavator' },
  sanitation: { problem: 'bins', vehicle: 'garbage_truck' },
  environment: { problem: 'fallen_tree', vehicle: 'pickup' },
  animal: { problem: 'cow', vehicle: 'van' },
  facility: { vehicle: 'pickup' },
}

/** Street objects. All of them are illustrative. */
function streetPlacements({ trees, poles, roads }: CityMap) {
  const items: Placement[] = []
  trees.forEach((t, i) => {
    const size = 0.95 + ((i * 37) % 60) / 100
    items.push({ model: 'tree', ...t, rot: i * 1.7, scale: size }, { model: 'tree_far', ...t, rot: i * 1.7, scale: size })
  })
  poles.forEach((p) => items.push({
    // The lamp hangs over the road, which lies to the right of the pole.
    model: 'streetlight', x: p.x, z: p.z, rot: -p.angle,
    pick: { kind: 'asset', infra: 'streetlight', id: p.id, label: INFRA_LABELS.streetlight },
  }))
  // Parked, not driving: moving traffic would look like tracked vehicles.
  // Nobody parks on a highway.
  roads.filter((r) => r.w > 4.6 && r.w < 9.5 && r.length > 20).forEach((r) => {
    for (let at = 9 + ((r.id * 5) % 9), k = r.id; at < r.length - 6; at += 13 + (k % 4) * 5, k += 1) {
      const side = k % 2 ? 1 : -1
      const spot = alongRoad(r, at, side * (r.w / 2 - 0.9))
      items.push({ model: k % 7 === 3 ? 'pickup' : 'car', x: spot.x, z: spot.z, rot: Math.PI / 2 - spot.angle + (side > 0 ? 0 : Math.PI), scale: 0.92 })
    }
    if (r.id % 2) items.push({ model: 'citizen', ...alongRoad(r, r.length * 0.4, r.w / 2 + 1.1), rot: r.id })
    if (r.id % 3 === 0) items.push({ model: 'citizen', ...alongRoad(r, r.length * 0.66, -r.w / 2 - 1.2), rot: r.id * 2 })
  })
  return items
}

function sitePlacements(state: CityState) {
  const items: Placement[] = []
  for (const p of state.placed) {
    if (['RESOLVED', 'CLOSED'].includes(p.record.status)) continue
    const { problem, vehicle } = SITE_PROPS[p.infra]
    const [cos, sin] = [Math.cos(p.anchor.angle), Math.sin(p.anchor.angle)]
    const at = (forward: number, side: number): Point => ({ x: p.site.x + forward * cos - side * sin, z: p.site.z + forward * sin + side * cos })
    const facing = Math.PI / 2 - p.anchor.angle
    const site: Pick = { kind: 'grievance', id: p.record.grievance_id }
    if (problem) items.push({ model: problem, ...at(0, 0), rot: facing, pick: site })
    items.push({ model: 'cone', ...at(4.6, 1.4), pick: site }, { model: 'cone', ...at(-4.6, 1.4), pick: site })
    if (state.crews.has(p.record.grievance_id)) {
      const crew: Pick = { kind: 'contractor', id: p.record.grievance_id }
      items.push(
        { model: vehicle, ...at(-9.5, 0), rot: facing, pick: crew },
        { model: 'worker', ...at(2.6, 2), rot: facing + 2.6, pick: crew },
        { model: 'worker', ...at(-2.8, -1.8), rot: facing - 0.6, pick: crew },
        { model: 'barricade', ...at(6.4, 0), rot: facing, pick: crew },
      )
    }
    if (p.record.evidence.pending_review) items.push({ model: 'officer', ...at(0.6, 3), rot: 0.4, pick: site })
  }
  return items
}

export function createCityEngine(container: HTMLElement, options: {
  map: CityMap
  motion: boolean
  onPick: (pick: Pick) => void
  onFrame: (project: (x: number, y: number, z: number) => { x: number; y: number; visible: boolean }) => void
  onReady: () => void
  onLost: () => void
}) {
  const { map, map: { half, roads, buildings, poles, terrainAt, groundAt, nearestRoad } } = options
  /** The first maps are 600 m wide. A larger one is seen from further away. */
  const large = half.x > 500
  const reach = large ? half.x / 300 : 1
  const overview = large ? LARGE_OVERVIEW : OVERVIEW
  /** Messages start beside the map, because no office address is recorded. */
  const DESK: Point = { x: -half.x - 14, z: 0 }
  const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' })
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.75))
  renderer.shadowMap.enabled = true
  renderer.shadowMap.type = THREE.PCFShadowMap
  // The city is still, so shadows are drawn again only when an object is added or removed.
  renderer.shadowMap.autoUpdate = false
  renderer.toneMapping = THREE.ACESFilmicToneMapping
  renderer.toneMappingExposure = 0.94
  const canvas = renderer.domElement
  canvas.style.cssText = 'display:block;width:100%;height:100%;touch-action:none;outline:none'
  canvas.setAttribute('aria-hidden', 'true')
  container.prepend(canvas)

  const scene = new THREE.Scene()
  scene.background = new THREE.Color(0xdcecf8)
  scene.fog = new THREE.Fog(0xdcecf8, 620 * reach, 1500 * reach)
  const pmrem = new THREE.PMREMGenerator(renderer)
  const room = new RoomEnvironment()
  const environment = pmrem.fromScene(room, 0.04)
  scene.environment = environment.texture
  scene.environmentIntensity = 0.32
  room.dispose()
  pmrem.dispose()

  const camera = new THREE.PerspectiveCamera(34, 1, 1.5, 2400 * reach)
  camera.position.copy(overview.position)
  const controls = new OrbitControls(camera, canvas)
  controls.target.copy(overview.target)
  controls.enableDamping = options.motion
  controls.dampingFactor = 0.09
  controls.minDistance = 18
  controls.maxDistance = 760 * reach
  controls.maxPolarAngle = 1.42
  controls.screenSpacePanning = false

  scene.add(new THREE.HemisphereLight(0xe6f2ff, 0xb59a74, 0.5))
  const sun = new THREE.DirectionalLight(0xffe9c9, 2.75)
  sun.position.set(230, 330, 170)
  sun.castShadow = true
  sun.shadow.mapSize.set(4096, 4096)
  sun.shadow.bias = -0.0006
  sun.shadow.normalBias = 0.3
  Object.assign(sun.shadow.camera, { left: -390, right: 390, top: 330, bottom: -330, near: 40, far: 900 })
  scene.add(sun)

  const owned: { dispose(): void }[] = [environment, sun]
  const own = <T extends { dispose(): void }>(item: T) => { owned.push(item); return item }
  const standard = (color: number, extra: THREE.MeshStandardMaterialParameters = {}) =>
    own(new THREE.MeshStandardMaterial({ color, roughness: 0.92, ...extra }))
  const shared: Record<string, THREE.Material> = {
    matte: standard(0xffffff, { vertexColors: true, roughness: 0.82 }),
    glass: standard(0xffffff, { vertexColors: true, roughness: 0.12, metalness: 0.35, envMapIntensity: 1.6 }),
    metal: standard(0xffffff, { vertexColors: true, roughness: 0.38, metalness: 0.65, envMapIntensity: 1.3 }),
    glow: standard(0xffffff, { vertexColors: true, roughness: 0.4, emissive: 0xffe7a8, emissiveIntensity: 0.6 }),
  }

  const pickable: THREE.Object3D[] = []
  const matrix = new THREE.Matrix4()
  const quaternion = new THREE.Quaternion()
  const up = new THREE.Vector3(0, 1, 0)

  function instanced(parent: THREE.Object3D, geometry: THREE.BufferGeometry, material: THREE.Material, list: Placement[], cast: boolean) {
    const mesh = new THREE.InstancedMesh(geometry, material, list.length)
    list.forEach((p, i) => {
      quaternion.setFromAxisAngle(up, p.rot ?? 0)
      matrix.compose(new THREE.Vector3(p.x, groundAt(p.x, p.z) + (p.y ?? 0.2), p.z), quaternion, new THREE.Vector3().setScalar(p.scale ?? 1))
      mesh.setMatrixAt(i, matrix)
      if (p.model === 'car' && material === shared.matte) mesh.setColorAt(i, CAR_TINTS[Math.abs(Math.round(p.x * 3 + p.z * 7)) % CAR_TINTS.length])
    })
    mesh.castShadow = cast
    mesh.receiveShadow = true
    mesh.computeBoundingSphere()
    if (list.some((p) => p.pick)) {
      mesh.userData.picks = list.map((p) => p.pick)
      pickable.push(mesh)
    }
    parent.add(mesh)
    return mesh
  }

  // --- Ground, streets and buried networks -------------------------------------------------
  const ground = new THREE.Group()
  scene.add(ground)
  let table: THREE.Mesh
  const texture = own(groundTexture(map))
  {
    const cells = large ? 300 : 150
    const plane = own(new THREE.PlaneGeometry(half.x * 2, half.z * 2, cells, cells).rotateX(-Math.PI / 2))
    const at = plane.attributes.position
    for (let i = 0; i < at.count; i += 1) at.setY(i, terrainAt(at.getX(i), at.getZ(i)))
    plane.computeVertexNormals()
    ground.add(new THREE.Mesh(plane, own(new THREE.MeshStandardMaterial({ map: texture, roughness: 0.96 }))))
    // The model ends at its mapped edge. Nothing is invented beyond it.
    const side: number[] = []
    const n = 60
    const edge = (k: number, turn: number): [number, number] => {
      const t = (k / n) * 2 - 1
      return ([[t * half.x, half.z], [half.x, -t * half.z], [-t * half.x, -half.z], [-half.x, t * half.z]] as [number, number][])[turn]
    }
    for (let turn = 0; turn < 4; turn += 1) for (let k = 0; k < n; k += 1) {
      const [[ax, az], [bx, bz]] = [edge(k, turn), edge(k + 1, turn)]
      const [ay, by] = [terrainAt(ax, az), terrainAt(bx, bz)]
      side.push(ax, -9, az, bx, -9, bz, bx, by, bz, ax, -9, az, bx, by, bz, ax, ay, az)
    }
    const skirt = own(new THREE.BufferGeometry())
    skirt.setAttribute('position', new THREE.Float32BufferAttribute(side, 3))
    skirt.computeVertexNormals()
    ground.add(new THREE.Mesh(skirt, standard(0xb79d78)))
    const plinth = new THREE.Mesh(own(new THREE.BoxGeometry(half.x * 2 + 14, 5, half.z * 2 + 14)), standard(0x274b63, { roughness: 0.6 }))
    plinth.position.y = -11.4
    ground.add(plinth)
    // Seen only through the open ground, when pipes are shown.
    const soil = new THREE.Mesh(own(new THREE.PlaneGeometry(half.x * 2, half.z * 2).rotateX(-Math.PI / 2)), standard(0xe2cfaa))
    soil.position.y = -8.8
    ground.add(soil)
    table = new THREE.Mesh(own(new THREE.CircleGeometry(1700 * reach, 48).rotateX(-Math.PI / 2)), standard(0xd3e3ee))
    table.position.y = -13.9
    ground.add(table)
    for (const mesh of ground.children) mesh.receiveShadow = true
  }
  const surfaces: Record<string, THREE.MeshStandardMaterial> = {
    roads: standard(0x596069, { roughness: 0.95 }),
    sidewalks: standard(0xc9c3b8),
    paths: standard(0xcdb894),
    parks: standard(0x86bb6d),
    water: standard(0x4f9fc4, { roughness: 0.12, metalness: 0.25, envMapIntensity: 1.6 }),
  }

  const box = own(new THREE.BoxGeometry(1, 1, 1))
  /** Flat paint on the road: `size` along and across the road. */
  function paint(items: { x: number; z: number; angle: number }[], long: number, wide: number) {
    const mesh = new THREE.InstancedMesh(box, standard(0xf4f2ea), items.length)
    items.forEach((m, i) => {
      quaternion.setFromAxisAngle(up, -m.angle)
      mesh.setMatrixAt(i, matrix.compose(new THREE.Vector3(m.x, groundAt(m.x, m.z) + 0.27, m.z), quaternion, new THREE.Vector3(long, 0.04, wide)))
    })
    mesh.receiveShadow = true
    mesh.computeBoundingSphere()
    ground.add(mesh)
  }
  // Bridge decks with railings and piers. Their look is illustrative.
  if (map.bridges.length) {
    const concrete = standard(0xd9d4c8)
    const beams: { x: number; y: number; z: number; turn: THREE.Quaternion; size: [number, number, number] }[] = []
    for (const b of map.bridges) {
      const line: Road = { id: -1, a: 0, b: 0, w: b.w, points: b.points, length: b.length }
      const steps = Math.max(1, Math.round(b.length / 5))
      for (let k = 0; k < steps; k += 1) {
        const [t0, t1] = [k / steps, (k + 1) / steps]
        const [p, q] = [alongRoad(line, b.length * t0), alongRoad(line, b.length * t1)]
        const [y0, y1] = [b.heightAt(t0), b.heightAt(t1)]
        const along = new THREE.Vector3(q.x - p.x, y1 - y0, q.z - p.z)
        const long = along.length() + 0.1
        const turn = new THREE.Quaternion().setFromEuler(new THREE.Euler(0, -Math.atan2(along.z, along.x), Math.asin(along.y / along.length()), 'YXZ'))
        const middle = alongRoad(line, (b.length * (t0 + t1)) / 2)
        const y = (y0 + y1) / 2
        beams.push({ x: middle.x, y: y - 0.55, z: middle.z, turn, size: [long, 1.2, b.w + 2.4] })
        for (const side of [-1, 1]) {
          const rail = alongRoad(line, (b.length * (t0 + t1)) / 2, side * (b.w / 2 + 1.05))
          beams.push({ x: rail.x, y: y + 0.55, z: rail.z, turn, size: [long, 0.9, 0.25] })
        }
        const bed = terrainAt(middle.x, middle.z) - 2
        if (b.length > 60 && k % 6 === 3 && y - bed > 3) beams.push({ x: middle.x, y: (y - 1 + bed) / 2, z: middle.z, turn: new THREE.Quaternion().setFromAxisAngle(up, -middle.angle), size: [1.6, y - 1 - bed, b.w * 0.75] })
      }
      const deck = new THREE.Mesh(own(ribbon(b.points, b.w, 0.14)), surfaces.roads)
      deck.geometry.computeVertexNormals()
      deck.receiveShadow = true
      deck.userData.pickAt = (at: THREE.Vector3): Pick => ({ kind: 'asset', infra: 'road', id: `ROAD-${nearestRoad(at).road.id + 1}`, label: 'Bridge' })
      pickable.push(deck)
      ground.add(deck)
    }
    const mesh = new THREE.InstancedMesh(box, concrete, beams.length)
    beams.forEach((m, i) => mesh.setMatrixAt(i, matrix.compose(new THREE.Vector3(m.x, m.y, m.z), m.turn, new THREE.Vector3(...m.size))))
    mesh.castShadow = true
    mesh.receiveShadow = true
    mesh.computeBoundingSphere()
    ground.add(mesh)
  }
  const wide = roads.filter((r) => r.w > 6.5)
  paint(wide.flatMap((r) => Array.from({ length: Math.floor((r.length - 6) / 6) }, (_, k) => alongRoad(r, 5 + k * 6))), 2.6, 0.2)
  const busy = (n: number) => roads.filter((r) => r.a === n || r.b === n).length > 2
  paint(wide.filter((r) => r.length > 26).flatMap((r) => [...(busy(r.a) ? [8] : []), ...(busy(r.b) ? [r.length - 8] : [])].flatMap((at) =>
    Array.from({ length: Math.floor((r.w - 1) / 1.1) }, (_, k) => alongRoad(r, at, -r.w / 2 + 1 + k * 1.1)))), 2.8, 0.55)

  const buried = new THREE.Group()
  buried.visible = false
  scene.add(buried)
  const DEPTH = { water: 1.6, drainage: 3.2 } as const
  const SIDE = { water: 0.25, drainage: -0.25 } as const
  const pipe = own(new THREE.CylinderGeometry(1, 1, 1, 12).rotateZ(Math.PI / 2))
  const right = new THREE.Vector3(1, 0, 0)
  function network(kind: 'water' | 'drainage', radius: number) {
    const material = standard(new THREE.Color(INFRA_COLORS[kind]).getHex(), { roughness: 0.4, metalness: 0.3 })
    const list = roads.flatMap((road) => {
      const steps = Math.max(1, Math.round(road.length / 12))
      return Array.from({ length: steps }, (_, k) => {
        const [a, b] = [k, k + 1].map((i) => { const p = alongRoad(road, (road.length * i) / steps, road.w * SIDE[kind]); return new THREE.Vector3(p.x, groundAt(p.x, p.z) - DEPTH[kind], p.z) })
        return { road, a, b }
      })
    })
    const mesh = new THREE.InstancedMesh(pipe, material, list.length)
    list.forEach(({ a, b }, i) => {
      const along = b.clone().sub(a)
      const length = along.length()
      quaternion.setFromUnitVectors(right, along.normalize())
      mesh.setMatrixAt(i, matrix.compose(a.clone().add(b).multiplyScalar(0.5), quaternion, new THREE.Vector3(length + 0.3, radius, radius)))
    })
    mesh.renderOrder = 2
    mesh.computeBoundingSphere()
    mesh.userData.picks = list.map(({ road }): Pick => ({ kind: 'asset', infra: kind, id: `${kind === 'water' ? 'WATER' : 'DRAIN'}-${road.id + 1}`, label: INFRA_LABELS[kind] }))
    mesh.userData.buried = true
    pickable.push(mesh)
    buried.add(mesh)
  }
  network('water', 0.6)
  network('drainage', 0.95)

  const power = new THREE.Group()
  power.visible = false
  scene.add(power)
  {
    // One wire along every road, from pole to pole and on to the poles of the next piece.
    const points: THREE.Vector3[] = []
    for (const road of roads) {
      const row = [0, ...poles.filter((p) => p.road === road.id).map((_, n) => road.length * (n ? 0.75 : 0.25)), road.length].map((at) => alongRoad(road, at, -road.w / 2 - 0.9))
      for (let i = 1; i < row.length; i += 1) for (let k = 0; k < 6; k += 1) {
        const sag = (t: number) => {
          const [x, z] = [THREE.MathUtils.lerp(row[i - 1].x, row[i].x, t), THREE.MathUtils.lerp(row[i - 1].z, row[i].z, t)]
          return new THREE.Vector3(x, groundAt(x, z) + 8.2 - Math.sin(t * Math.PI) * 0.5, z)
        }
        points.push(sag(k / 6), sag((k + 1) / 6))
      }
    }
    power.add(new THREE.LineSegments(own(new THREE.BufferGeometry().setFromPoints(points)), own(new THREE.LineBasicMaterial({ color: 0x7a5a00 }))))
  }

  // --- Models ----------------------------------------------------------------------------
  const city = new THREE.Group()
  const streets = new THREE.Group()
  const nearDetail = new THREE.Group()
  const farDetail = new THREE.Group()
  const sites = new THREE.Group()
  const overlay = new THREE.Group()
  const links = new THREE.Group()
  const effects = new THREE.Group()
  scene.add(city, streets, nearDetail, farDetail, sites, overlay, links, effects)

  const NO_SHADOW = new Set(['bench', 'cone', 'citizen', 'tree_far', 'pothole'])
  function place(parent: THREE.Object3D, parts: Map<string, Parts>, items: Placement[], split: boolean) {
    const groups = new Map<string, Placement[]>()
    for (const item of items) {
      // One batch per tile of the city, so batches outside the view are culled.
      const quarter = split ? `${Math.floor(item.x / 150)}:${Math.floor(item.z / 150)}` : ''
      const key = `${item.model}|${quarter}`
      const held = groups.get(key)
      if (held) held.push(item)
      else groups.set(key, [item])
    }
    for (const [key, list] of groups) {
      const [model, tile] = key.split('|')
      for (const part of parts.get(model) ?? []) {
        const mesh = instanced(parent, part.geometry, shared[part.material] ?? shared.matte, list, !NO_SHADOW.has(model))
        const [x, z] = tile.split(':').map((n) => (Number(n) + 0.5) * 150)
        mesh.userData.middle = { x, z }
      }
    }
  }

  function clear(group: THREE.Object3D) {
    for (const child of [...group.children]) {
      group.remove(child)
      const at = pickable.indexOf(child)
      if (at >= 0) pickable.splice(at, 1)
      if (child instanceof THREE.InstancedMesh) child.dispose()
      const temp = child.userData.temp as { dispose(): void }[] | undefined
      temp?.forEach((t) => t.dispose())
    }
  }

  const gold = standard(0xffffff, { vertexColors: true, roughness: 0.24, metalness: 0.75, envMapIntensity: 2.2 })
  let road: THREE.Object3D | null = null
  /** The building whose outline holds the point, moved slightly inwards from the wall that was hit. */
  function buildingAt(at: THREE.Vector3, normal?: THREE.Vector3): Pick | undefined {
    const [x, z] = [at.x - (normal?.x ?? 0) * 0.6, at.z - (normal?.z ?? 0) * 0.6]
    const index = buildings.findIndex((b) => insideRing({ x, z }, b.rings[0]))
    if (index < 0) return undefined
    const named = map.places.find((l) => insideRing(l, buildings[index].rings[0]))
    return { kind: 'asset', infra: 'building', id: `BUILDING-${index + 1}`, label: named?.name ?? `Building, about ${Math.round(buildings[index].h)} m high` }
  }

  /** Building tiles of a large map: simple from afar, with all their parts nearby. */
  const blocks: { x: number; z: number; far: THREE.Mesh[]; near: THREE.Mesh[] | null; draw: () => THREE.Mesh[] }[] = []
  let settled = ''
  let parts: Map<string, Parts> | null = null
  let state: CityState | null = null
  let siteKey = ''
  let motion = options.motion
  let disposed = false
  let dirty = true
  const requestShadows = () => { renderer.shadowMap.needsUpdate = true; dirty = true }

  void loadLibrary(map).then((loaded) => {
    if (disposed) return
    parts = loaded
    for (const part of loaded.get(`${map.id}_ground`) ?? []) {
      const mesh = new THREE.Mesh(part.geometry, surfaces[part.material] ?? surfaces.sidewalks)
      mesh.receiveShadow = true
      if (part.material === 'roads') {
        road = mesh
        mesh.userData.pickAt = (at: THREE.Vector3): Pick => ({ kind: 'asset', infra: 'road', id: `ROAD-${nearestRoad(at).road.id + 1}`, label: INFRA_LABELS.road })
        pickable.push(mesh)
      }
      ground.add(mesh)
    }
    groundMaterials.push(...Object.values(surfaces))
    const solid = (geometry: THREE.BufferGeometry, material: THREE.Material, pickAt: (at: THREE.Vector3, normal?: THREE.Vector3) => Pick | undefined) => {
      const mesh = new THREE.Mesh(geometry, material)
      mesh.castShadow = true
      mesh.receiveShadow = true
      mesh.userData.pickAt = pickAt
      pickable.push(mesh)
      city.add(mesh)
      return mesh
    }
    for (const part of loaded.get('hazur_sahib') ?? []) {
      solid(part.geometry, part.material === 'metal' ? gold : shared.matte, () => ({ kind: 'asset', infra: 'building', id: 'HAZUR-SAHIB', label: SHRINE_LABEL }))
    }
    const facades = new Map<string, THREE.Material>()
    const facadeMaterial = (facade: Parameters<typeof facadeTexture>[0]) => {
      const held = facades.get(facade)
      if (held) return held
      const picture = facadeTexture(facade)
      if (picture) own(picture)
      const material = own(new THREE.MeshStandardMaterial({ map: picture, vertexColors: true, roughness: facade === 'office' ? 0.45 : 0.86, side: facade === 'plain' ? THREE.DoubleSide : THREE.FrontSide }))
      facades.set(facade, material)
      return material
    }
    const { many, tiles } = buildingTiles(map)
    for (const tile of tiles) {
      const draw = (detailed: boolean) => tile.build(detailed).map(({ facade, geometry }) => solid(own(geometry), facadeMaterial(facade), buildingAt))
      const first = draw(!many)
      if (many) blocks.push({ x: tile.x, z: tile.z, far: first, near: null, draw: () => draw(true) })
    }
    const all = streetPlacements(map)
    const near = new Set(['tree', 'citizen'])
    place(streets, loaded, all.filter((p) => !near.has(p.model) && p.model !== 'tree_far'), true)
    place(nearDetail, loaded, all.filter((p) => near.has(p.model)), true)
    place(farDetail, loaded, all.filter((p) => p.model === 'tree_far'), true)
    settled = ''
    if (state) update(state)
    requestShadows()
    options.onReady()
  }).catch((e) => { console.warn('The 3D city could not be drawn.', e); if (!disposed) options.onLost() })

  const flat = (color: string, opacity: number) => new THREE.MeshBasicMaterial({
    color, transparent: true, opacity, depthWrite: false, side: THREE.DoubleSide, toneMapped: false,
  })
  function temp(group: THREE.Object3D, geometry: THREE.BufferGeometry, material: THREE.Material, position: [number, number, number], rotation: [number, number, number] = [0, 0, 0]) {
    const mesh = new THREE.Mesh(geometry, material)
    mesh.position.set(...position)
    mesh.rotation.set(...rotation)
    mesh.userData.temp = [geometry, material]
    mesh.renderOrder = 5
    group.add(mesh)
    return mesh
  }

  const pulses: THREE.Mesh[] = []
  function highlight(p: PlacedCase) {
    const color = INFRA_COLORS[p.infra]
    const y = groundAt(p.x, p.z)
    const ring = temp(overlay, draped(new THREE.RingGeometry(5.6, 6.4, 48), p, 0.5), flat(color, 0.9), [p.x, y, p.z])
    pulses.push(ring)
    // The circle of uncertainty that the citizen's device reported.
    const accuracy = p.record.position?.accuracy_metres ?? 0
    if (accuracy > 8) {
      const radius = Math.min(accuracy, 200)
      temp(overlay, draped(new THREE.RingGeometry(radius - 1.2, radius, 96), p, 0.6), flat(color, 0.55), [p.x, y, p.z])
      temp(overlay, draped(new THREE.RingGeometry(0.01, radius, 64, 16), p, 0.5), flat(color, 0.07), [p.x, y, p.z])
    }
    const piece = p.anchor.road === undefined ? undefined : roads[p.anchor.road]
    if (piece && (p.infra === 'water' || p.infra === 'drainage')) {
      const kind = p.infra
      const steps = Math.max(2, Math.round(piece.length / 6))
      const line = Array.from({ length: steps + 1 }, (_, k) => { const at = alongRoad(piece, (piece.length * k) / steps, piece.w * SIDE[kind]); return new THREE.Vector3(at.x, groundAt(at.x, at.z) - DEPTH[kind], at.z) })
      temp(overlay, new THREE.TubeGeometry(new THREE.CatmullRomCurve3(line), steps * 2, kind === 'water' ? 0.8 : 1.15, 12), flat(color, 0.85), [0, 0, 0])
    }
    if (piece && ['road', 'water', 'drainage'].includes(p.infra)) temp(overlay, ribbon(piece.points, piece.w, 0.36), flat(color, p.infra === 'road' ? 0.42 : 0.18), [0, 0, 0])
    if (p.infra === 'streetlight') {
      temp(overlay, new THREE.ConeGeometry(4.2, 8.2, 32, 1, true), flat('#ffd666', 0.28), [p.x, y + 4.4, p.z])
    }
    if (['environment', 'sanitation', 'animal', 'facility'].includes(p.infra)) {
      temp(overlay, draped(new THREE.RingGeometry(0.01, 9, 48, 5), p, 0.45), flat(color, 0.2), [p.x, y, p.z])
    }
  }

  /** Lays a flat shape on the terrain around a point. */
  function draped(shape: THREE.BufferGeometry, at: Point, lift: number) {
    shape.rotateX(-Math.PI / 2)
    const v = shape.attributes.position
    const middle = groundAt(at.x, at.z)
    for (let i = 0; i < v.count; i += 1) v.setY(i, groundAt(at.x + v.getX(i), at.z + v.getZ(i)) - middle + lift)
    return shape
  }

  /** A flat band that follows a line over the terrain. */
  function ribbon(line: Point[], width: number, lift: number) {
    const path = line.flatMap((p, i) => {
      if (!i) return [p]
      const from = line[i - 1]
      const steps = Math.max(1, Math.ceil(Math.hypot(p.x - from.x, p.z - from.z) / 3))
      return Array.from({ length: steps }, (_, k) => ({ x: THREE.MathUtils.lerp(from.x, p.x, (k + 1) / steps), z: THREE.MathUtils.lerp(from.z, p.z, (k + 1) / steps) }))
    })
    const across = Math.max(1, Math.ceil(width / 2.5))
    const position: number[] = []
    const index: number[] = []
    path.forEach((p, i) => {
      const [a, b] = [path[Math.max(0, i - 1)], path[Math.min(path.length - 1, i + 1)]]
      const length = Math.hypot(b.x - a.x, b.z - a.z) || 1
      const [nx, nz] = [(-(b.z - a.z) / length) * (width / 2), ((b.x - a.x) / length) * (width / 2)]
      for (let k = 0; k <= across; k += 1) {
        const share = 1 - (2 * k) / across
        position.push(p.x + nx * share, groundAt(p.x + nx * share, p.z + nz * share) + lift, p.z + nz * share)
      }
      const row = across + 1
      if (i) for (let k = 0; k < across; k += 1) {
        const [c, d] = [(i - 1) * row + k, i * row + k]
        index.push(c, d, c + 1, c + 1, d, d + 1)
      }
    })
    const g = new THREE.BufferGeometry()
    g.setAttribute('position', new THREE.Float32BufferAttribute(position, 3))
    g.setIndex(index)
    return g
  }
  /** A path along the real streets. It is an illustration, not navigation or GPS. */
  const route = (from: Point, to: Point, color: string, opacity: number) =>
    temp(links, ribbon(map.routeFromOutside(from, to), 1.8, 0.42), flat(color, opacity), [0, 0, 0])
  const arcOf = (from: Point, to: Point, base = 9) => {
    const lift = base + Math.hypot(to.x - from.x, to.z - from.z) * 0.3
    return new THREE.QuadraticBezierCurve3(
      new THREE.Vector3(from.x, groundAt(from.x, from.z) + base, from.z), new THREE.Vector3((from.x + to.x) / 2, groundAt(to.x, to.z) + base + lift, (from.z + to.z) / 2), new THREE.Vector3(to.x, groundAt(to.x, to.z) + 1.5, to.z),
    )
  }
  const departmentPoint = (p: PlacedCase): Point => state?.departments.find((d) => d.id === p.record.department_id) ?? DESK

  function drawLinks(next: CityState) {
    clear(links)
    const chosen = next.placed.filter((p) => p.record.grievance_id === next.selectedId)
    // shortcut: twelve links in the city view, raise if officers ask to see more at once
    const listed = (test: (p: PlacedCase) => boolean) => (chosen.length ? chosen.filter(test) : next.placed.filter(test).slice(0, 12))
    if (next.layers.routes) {
      for (const p of listed((c) => Boolean(c.record.contractor?.work_order_id))) {
        route(departmentPoint(p), p.site, INFRA_COLORS[p.infra], chosen.length ? 0.85 : 0.4)
      }
    }
    if (next.layers.communications) {
      for (const p of listed((c) => c.record.recent_events.some((e) => e.category === 'communication'))) {
        const last = p.record.recent_events.filter((e) => e.category === 'communication').at(-1)
        const delivery = (last?.delivery_status ?? '').toUpperCase()
        const color = delivery === 'DELIVERED' ? '#2f8a4e' : /FAIL|NOT_CONFIGURED/.test(delivery) ? '#c0392f' : '#c98311'
        temp(links, new THREE.TubeGeometry(arcOf(DESK, p, 14), 28, chosen.length ? 0.55 : 0.6, 6), flat(color, chosen.length ? 0.85 : 0.5), [0, 0, 0])
      }
    }
  }

  const groundMaterials = [...new Set(ground.children.slice(0, 1).map((m) => (m as THREE.Mesh).material as THREE.MeshStandardMaterial))]
  function update(next: CityState) {
    surround(next.outside)
    state = next
    if (parts) {
      const items = sitePlacements(next)
      const key = items.map((i) => `${i.model}${i.x.toFixed(1)}:${i.z.toFixed(1)}${i.pick && 'id' in i.pick ? i.pick.id : ''}`).join()
      if (key !== siteKey) {
        siteKey = key
        clear(sites)
        place(sites, parts, items, false)
        requestShadows()
      }
    }
    clear(overlay)
    pulses.length = 0
    const selected = next.placed.find((p) => p.record.grievance_id === next.selectedId)
    if (selected) highlight(selected)
    const reveal = next.layers.underground || Boolean(selected && selected.anchor.road !== undefined && ['water', 'drainage'].includes(selected.infra))
    buried.visible = reveal
    for (const m of groundMaterials) {
      if (m.transparent !== reveal) { m.transparent = reveal; m.needsUpdate = true }
      m.opacity = reveal ? 0.42 : 1
      m.depthWrite = !reveal
    }
    power.visible = next.layers.power || selected?.infra === 'streetlight'
    drawLinks(next)
    dirty = true
  }

  // --- Event animation -------------------------------------------------------------------
  function play(caseId: string, visual: EventVisual) {
    const p = state?.placed.find((c) => c.record.grievance_id === caseId)
    if (!p || !motion || effects.children.length > 24) return
    const target: Point = visual.origin === 'department' && visual.motion !== 'send' ? departmentPoint(p) : p
    const finish = (mesh: THREE.Mesh) => {
      effects.remove(mesh)
      for (const item of mesh.userData.temp as { dispose(): void }[]) item.dispose()
    }
    const ring = (at: Point, delay: number, size: number) => {
      const material = flat(visual.color, 0)
      const mesh = temp(effects, new THREE.RingGeometry(0.82, 1, 48), material, [at.x, groundAt(at.x, at.z) + 0.7, at.z], [-Math.PI / 2, 0, 0])
      gsap.timeline({ delay, onComplete: finish, onCompleteParams: [mesh] })
        .set(material, { opacity: 0.95 })
        .fromTo(mesh.scale, { x: 1, y: 1 }, { x: size, y: size, duration: 1.3, ease: 'power2.out' }, 0)
        .to(material, { opacity: 0, duration: 0.7 }, 0.6)
    }
    if (visual.motion === 'send' || visual.motion === 'arrive') {
      const curve = arcOf(visual.origin === 'department' ? departmentPoint(p) : DESK, p, 14)
      const mesh = temp(effects, new THREE.IcosahedronGeometry(1.1, 2), flat(visual.color, 1), [0, 0, 0])
      const at = { t: 0 }
      gsap.to(at, {
        t: 1, duration: 1.4, ease: 'power1.inOut',
        onUpdate: () => { curve.getPoint(at.t, mesh.position) },
        onComplete: finish, onCompleteParams: [mesh],
      })
      ring(p, 1.35, 9)
    } else if (visual.motion === 'alert') {
      ring(target, 0, 11)
      ring(target, 0.45, 11)
    } else {
      ring(target, 0, visual.motion === 'success' ? 13 : 9)
    }
  }

  // --- Street map around the model ----------------------------------------------------------
  const TABLE = -13.9
  let outside: Point[] = []
  const drawn = new Set<string>()
  const tiles = new THREE.Group()
  scene.add(tiles)
  const loader = new THREE.TextureLoader()
  /** How far one can see and move: the model alone, or also the street map around it. */
  function limits(wide: boolean) {
    tiles.visible = wide
    camera.far = wide ? 60_000 : 2400 * reach
    if (!wide) camera.near = 1.5
    camera.updateProjectionMatrix()
    controls.maxDistance = wide ? 16_000 : 760 * reach
    Object.assign(scene.fog as THREE.Fog, wide ? { near: 14_000, far: 45_000 } : { near: 620 * reach, far: 1500 * reach })
    table.scale.setScalar(wide ? 30_000 / (1700 * reach) : 1)
    // The table and the tiles lie in one plane, so they are painted in order and hide nothing.
    table.renderOrder = wide ? -20 : 0
    ;(table.material as THREE.Material).depthWrite = !wide
    settled = ''
    dirty = true
  }
  function surround(points: Point[]) {
    const changed = Boolean(outside.length) !== Boolean(points.length)
    outside = points
    if (changed && points.length) limits(true)
    for (const tile of surroundings(map, points)) {
      if (drawn.has(tile.url)) continue
      drawn.add(tile.url)
      loader.load(tile.url, (texture) => {
        if (disposed) { texture.dispose(); return }
        texture.colorSpace = THREE.SRGBColorSpace
        texture.anisotropy = 8
        const mesh = new THREE.Mesh(
          own(new THREE.PlaneGeometry(tile.width, tile.depth).rotateX(-Math.PI / 2)),
          own(new THREE.MeshBasicMaterial({ map: own(texture), toneMapped: false, depthWrite: false })),
        )
        mesh.position.set(tile.x, TABLE, tile.z)
        mesh.renderOrder = tile.width > 1000 ? -19 : -18
        tiles.add(mesh)
        dirty = true
      }, undefined, () => { drawn.delete(tile.url) })
    }
    if (!changed) return
    reset()
    // The wide limits stay until the camera has flown back, or it would jump.
    if (!points.length) gsap.delayedCall(motion ? 1.2 : 0, () => { if (!disposed && !outside.length) limits(false) })
  }
  /** The model and every issue beside it, seen from the south. */
  function wideView() {
    const box = new THREE.Box3().setFromPoints([...outside, { x: -half.x, z: -half.z }, { x: half.x, z: half.z }].map((p) => new THREE.Vector3(p.x, 0, p.z)))
    const center = box.getCenter(new THREE.Vector3())
    const size = box.getSize(new THREE.Vector3())
    // A little further south, so that no pin lies under the caption.
    center.z += size.z * 0.1
    const distance = Math.max(size.z * 1.9, (size.x * 2.4) / camera.aspect)
    return { center, position: center.clone().add(new THREE.Vector3(0, 0.84, 0.54).multiplyScalar(distance)) }
  }

  // --- Camera ----------------------------------------------------------------------------
  function fly(target: THREE.Vector3, position: THREE.Vector3) {
    gsap.killTweensOf([camera.position, controls.target])
    const duration = motion ? 1.15 : 0
    gsap.to(controls.target, { x: target.x, y: target.y, z: target.z, duration, ease: 'power3.inOut' })
    gsap.to(camera.position, { x: position.x, y: position.y, z: position.z, duration, ease: 'power3.inOut', onUpdate: () => { dirty = true } })
    dirty = true
  }
  /** The first of twelve directions from which no building hides the target. */
  function clearView(center: THREE.Vector3, reach: number) {
    const from = center.clone().setY(center.y + 1.8)
    const probe = new THREE.Raycaster(from, undefined, 0.5, reach * 1.2)
    let fallback: THREE.Vector3 | null = null
    for (const height of [0.75, 1.35, 2.4]) for (let i = 0; i < 12; i += 1) {
      const angle = 0.6 + (i % 2 ? -1 : 1) * Math.ceil(i / 2) * (Math.PI / 6)
      const offset = new THREE.Vector3(Math.sin(angle), height, Math.cos(angle)).setLength(reach)
      fallback ??= offset
      const blocked = [-0.09, 0, 0.09].some((turn) => {
        probe.set(from, offset.clone().applyAxisAngle(up, turn).normalize())
        return probe.intersectObjects(city.children, false).length > 0
      })
      if (!blocked) return offset
    }
    return fallback as THREE.Vector3
  }
  function focus(points: Point[]) {
    if (!points.length) return
    const bounds = new THREE.Box3().setFromPoints(points.map((p) => new THREE.Vector3(p.x, groundAt(p.x, p.z), p.z)))
    const center = bounds.getCenter(new THREE.Vector3())
    const reach = Math.max(58, bounds.getSize(new THREE.Vector3()).length() * 1.7)
    fly(center, center.clone().add(clearView(center, reach)))
  }
  const overviewPosition = () => overview.position.clone().multiplyScalar(Math.max(1, 1.5 / camera.aspect))
  function reset() {
    if (!outside.length) return fly(overview.target, overviewPosition())
    const { center, position } = wideView()
    fly(center, position)
  }

  function nudge(action: 'left' | 'right' | 'up' | 'down' | 'in' | 'out' | 'turn-left' | 'turn-right') {
    const offset = camera.position.clone().sub(controls.target)
    if (action === 'in' || action === 'out') {
      const length = THREE.MathUtils.clamp(offset.length() * (action === 'in' ? 0.8 : 1.25), controls.minDistance, controls.maxDistance)
      return fly(controls.target.clone(), controls.target.clone().add(offset.setLength(length)))
    }
    if (action.startsWith('turn')) {
      return fly(controls.target.clone(), controls.target.clone().add(offset.applyAxisAngle(up, action === 'turn-left' ? 0.4 : -0.4)))
    }
    const forward = offset.clone().setY(0).normalize().negate()
    const right = forward.clone().cross(up)
    const step = offset.length() * 0.14
    const move = (action === 'left' || action === 'right' ? right : forward).multiplyScalar(action === 'right' || action === 'up' ? step : -step)
    fly(controls.target.clone().add(move), camera.position.clone().add(move))
  }

  // --- Input -----------------------------------------------------------------------------
  const raycaster = new THREE.Raycaster()
  let down: { x: number; y: number } | null = null
  const onDown = (e: PointerEvent) => {
    down = { x: e.clientX, y: e.clientY }
    gsap.killTweensOf([camera.position, controls.target])
  }
  const onUp = (e: PointerEvent) => {
    if (!down || Math.hypot(e.clientX - down.x, e.clientY - down.y) > 5 || e.button !== 0) return
    const rect = canvas.getBoundingClientRect()
    raycaster.setFromCamera(new THREE.Vector2(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1), camera)
    const targets = pickable.filter((o) => (o.userData.buried ? buried.visible : true) && o.visible && o.parent?.visible)
    const hits = raycaster.intersectObjects(targets, false)
    // A revealed pipe lies below the see-through road, so it wins over the road above it.
    const hit = hits.find((h) => h.object.userData.buried && hits[0].object === road) ?? hits[0]
    const chosen = hit?.instanceId === undefined
      ? (hit?.object.userData.pickAt as ((at: THREE.Vector3, normal?: THREE.Vector3) => Pick | undefined) | undefined)?.(hit.point, hit.normal)
      : (hit.object.userData.picks as (Pick | undefined)[])[hit.instanceId]
    if (chosen) options.onPick(chosen)
  }
  canvas.addEventListener('pointerdown', onDown)
  canvas.addEventListener('pointerup', onUp)
  controls.addEventListener('change', () => { dirty = true })
  const onLost = (e: Event) => { e.preventDefault(); options.onLost() }
  canvas.addEventListener('webglcontextlost', onLost)

  // --- Loop: draws only when something changed, and never while hidden ---------------------
  let onScreen = true
  const watcher = new IntersectionObserver(([entry]) => { onScreen = entry.isIntersecting; dirty = true })
  watcher.observe(container)
  let framed = false
  const resizer = new ResizeObserver(() => {
    const w = Math.max(container.clientWidth, 200)
    const h = Math.max(container.clientHeight, 200)
    renderer.setSize(w, h, false)
    camera.aspect = w / h
    camera.updateProjectionMatrix()
    if (!framed) { framed = true; if (!outside.length) camera.position.copy(overviewPosition()); else reset() }
    dirty = true
  })
  resizer.observe(container)

  const projected = new THREE.Vector3()
  const project = (x: number, y: number, z: number) => {
    const beside = Math.abs(x) > half.x || Math.abs(z) > half.z
    projected.set(x, y + (beside && outside.length ? TABLE : groundAt(x, z)), z).project(camera)
    return {
      x: (projected.x + 1) * 0.5 * container.clientWidth,
      y: (1 - projected.y) * 0.5 * container.clientHeight,
      visible: projected.z < 1 && Math.abs(projected.x) < 1.05 && Math.abs(projected.y) < 1.05,
    }
  }
  /** On a large map only the surroundings of the target get small parts, street objects and sharp shadows. */
  function settle() {
    const distance = camera.position.distanceTo(controls.target)
    const { x, z } = controls.target
    const key = [x / 50, z / 50, Math.log2(distance) * 3].map(Math.round).join()
    if (key === settled) return
    settled = key
    // Far away, a near plane further out keeps the streets from flickering through the ground.
    camera.near = Math.max(1.5, distance * 0.015)
    camera.updateProjectionMatrix()
    const within = (at: Point, metres: number) => Math.hypot(at.x - x, at.z - z) < metres
    const close = distance < NEAR_DETAIL
    for (const mesh of nearDetail.children) mesh.visible = close && within(mesh.userData.middle as Point, 330)
    for (const mesh of farDetail.children) mesh.visible = !(close && within(mesh.userData.middle as Point, 330))
    for (const mesh of streets.children) mesh.visible = distance < 620 && within(mesh.userData.middle as Point, 480)
    let built = 0
    for (const block of blocks) {
      const wanted = distance < 480 && within(block, 400)
      // Two tiles a frame, so a flight stays smooth.
      if (wanted && !block.near) {
        if (built === 2) { settled = ''; dirty = true; continue }
        built += 1
        block.near = block.draw()
      }
      for (const mesh of block.far) mesh.visible = !wanted
      for (const mesh of block.near ?? []) mesh.visible = wanted
    }
    const wide = THREE.MathUtils.clamp(distance / 520, 0.6, reach)
    const middle = wide === reach ? { x: 0, z: 0 } : { x, z }
    sun.position.set(middle.x + 230 * wide, 330 * wide, middle.z + 170 * wide)
    sun.target.position.set(middle.x, 0, middle.z)
    sun.target.updateMatrixWorld()
    sun.shadow.normalBias = 0.3 * wide
    Object.assign(sun.shadow.camera, { left: -390 * wide, right: 390 * wide, top: 330 * wide, bottom: -330 * wide, near: 40 * wide, far: 900 * wide })
    sun.shadow.camera.updateProjectionMatrix()
    renderer.shadowMap.needsUpdate = true
  }

  let raf = 0
  const loop = (now: number) => {
    raf = requestAnimationFrame(loop)
    if (!onScreen || document.hidden) return
    controls.update()
    const pulsing = motion && pulses.length > 0
    if (!dirty && !effects.children.length && !pulsing) return
    dirty = false
    if (pulsing) for (const mesh of pulses) mesh.scale.setScalar(1 + Math.sin(now / 420) * 0.07)
    if (large) settle()
    else {
      const near = camera.position.distanceTo(controls.target) < NEAR_DETAIL
      if (outside.length) { camera.near = Math.max(1.5, camera.position.distanceTo(controls.target) * 0.015); camera.updateProjectionMatrix() }
      if (nearDetail.visible !== near) { nearDetail.visible = near; farDetail.visible = !near; renderer.shadowMap.needsUpdate = true }
    }
    renderer.render(scene, camera)
    options.onFrame(project)
  }
  raf = requestAnimationFrame(loop)

  return {
    update,
    play,
    focus,
    reset,
    nudge,
    refreshLabels: () => { dirty = true },
    setMotion(value: boolean) { motion = value; controls.enableDamping = value; dirty = true },
    distance: () => camera.position.distanceTo(controls.target),
    stats: () => ({ calls: renderer.info.render.calls, triangles: renderer.info.render.triangles, geometries: renderer.info.memory.geometries }),
    dispose() {
      disposed = true
      cancelAnimationFrame(raf)
      watcher.disconnect()
      resizer.disconnect()
      gsap.killTweensOf([camera.position, controls.target])
      for (const mesh of effects.children) gsap.killTweensOf([mesh.scale, (mesh as THREE.Mesh).material])
      for (const group of [sites, overlay, links, effects, city, streets, nearDetail, farDetail]) clear(group)
      for (const child of [...ground.children, ...buried.children]) if (child instanceof THREE.InstancedMesh) child.dispose()
      owned.forEach((item) => item.dispose())
      // The shared model geometry stays cached; only this context's copies are released.
      parts?.forEach((list) => list.forEach((part) => part.geometry.dispose()))
      canvas.removeEventListener('pointerdown', onDown)
      canvas.removeEventListener('pointerup', onUp)
      canvas.removeEventListener('webglcontextlost', onLost)
      controls.dispose()
      renderer.dispose()
      canvas.remove()
    },
  }
}

export type CityEngine = ReturnType<typeof createCityEngine>
