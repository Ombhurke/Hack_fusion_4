import gsap from 'gsap'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import {
  BLOCK, BLOCKS, CITY_HALF, DEPARTMENT_SITES, HALL, INFRA_COLORS, INFRA_LABELS, PITCH, POLES, ROAD, ROAD_LINES, SPAN,
  type EventVisual, type InfraKind, type PlacedCase, type PlacedDepartment, type Point,
} from './cityModel'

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
  departments: PlacedDepartment[]
  /** Cases with recorded work in progress. Only these show a crew. */
  crews: Set<string>
  selectedId: string | null
  layers: CityLayers
}

interface Placement { model: string; x: number; z: number; y?: number; rot?: number; scale?: number; pick?: Pick }
type Parts = { geometry: THREE.BufferGeometry; material: string }[]

const MODELS = [
  'municipal_hall', 'apartment', 'office', 'shops', 'house', 'water_tower', 'depot', 'streetlight', 'tree', 'tree_far',
  'fallen_tree', 'pickup', 'bucket_truck', 'tanker', 'garbage_truck', 'excavator', 'van', 'car', 'worker', 'officer',
  'citizen', 'cow', 'bins', 'barricade', 'cone', 'pipe_works', 'pothole', 'drain', 'bench',
]
const OVERVIEW = { position: new THREE.Vector3(128, 142, 182), target: new THREE.Vector3(0, 0, 6) }
const NEAR_DETAIL = 175
/** Slight facade tints, so repeated buildings do not look copied. */
const TINTS = [0xffffff, 0xf7ead9, 0xe3eef6, 0xf3e2d8, 0xe6efe2, 0xf6f0dc].map((c) => new THREE.Color(c))
const TINTED = new Set(['apartment', 'house', 'shops', 'office'])

// Geometry is parsed once per page load and shared by every mount of the city.
let library: Promise<Map<string, Parts>> | null = null

function loadLibrary() {
  library ??= (async () => {
    const loader = new GLTFLoader()
    const base = `${import.meta.env.BASE_URL}city/`
    const entries = await Promise.all(MODELS.map(async (name) => {
      const gltf = await loader.loadAsync(`${base}${name}.glb`)
      const parts: Parts = []
      gltf.scene.traverse((node) => {
        if (!(node instanceof THREE.Mesh)) return
        const material = node.material as THREE.MeshStandardMaterial
        parts.push({ geometry: node.geometry as THREE.BufferGeometry, material: material.name })
        material.dispose()
      })
      return [name, parts] as const
    }))
    return new Map(entries)
  })()
  library.catch(() => { library = null })
  return library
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

function cityPlacements() {
  const items: Placement[] = []
  const add = (model: string, x: number, z: number, rot = 0, label?: string, scale = 1) => items.push({
    model, x, z, rot, scale,
    pick: label ? { kind: 'asset', infra: 'building', id: `${model}:${x}:${z}`, label } : undefined,
  })
  BLOCKS.forEach((row, r) => row.forEach((kind, c) => {
    const cx = (c - 2) * PITCH
    const cz = (r - 2) * PITCH
    const isDepartment = DEPARTMENT_SITES.some((d) => d.x === cx && d.z === cz)
    if (kind === 'apartments') {
      for (const [dx, dz, a] of [[-12, -11, 0], [9, -11, 0], [-12, 9, 0]]) add('apartment', cx + dx, cz + dz, a, 'Residential building')
      add(isDepartment ? 'office' : 'apartment', cx + 9, cz + 8, 0, 'Residential building')
    } else if (kind === 'offices') {
      add('office', cx, cz, 0, 'Office building')
      add('office', cx - 13.4, cz - 12, Math.PI / 2, 'Office building', 0.8)
      add('shops', cx + 9, cz - 15, Math.PI, 'Shops')
    } else if (kind === 'shops') {
      add('shops', cx - 10, cz + 11, 0, 'Shops')
      add('shops', cx + 10.6, cz + 11, 0, 'Shops')
      add('shops', cx - 10, cz - 13, Math.PI, 'Shops')
      add(isDepartment ? 'office' : 'house', cx + 10, cz - 10, Math.PI, 'Residential building')
    } else if (kind === 'houses') {
      for (const dx of [-14, 0, 14]) {
        add('house', cx + dx, cz + 11, 0, 'Residential house')
        add('house', cx + dx, cz - 11, Math.PI, 'Residential house')
      }
    } else if (kind === 'works') {
      add('depot', cx, cz - 4, 0, 'Municipal works depot')
      add('water_tower', cx + 15, cz + 12, 0, 'Water tower')
      add('pickup', cx - 9, cz + 9, Math.PI / 2)
    } else if (kind === 'civic') {
      add('municipal_hall', HALL.x, HALL.z, 0, 'Municipal hall')
    }
    const park = kind === 'park' || kind === 'lake'
    const spots: [number, number][] = park
      ? [[-17, -17], [-8, -18], [3, -17], [15, -16], [18, -5], [17, 8], [15, 18], [4, 17], [-9, 18], [-18, 12], [-18, -2], [-5, -8], [8, -6], [-7, 7], [9, 8]]
      : [[-20, -20], [20, -20], [-20, 20], [20, 20], [0, -20.4], [-20.4, 2], [20.4, 0]]
    spots.forEach(([dx, dz], i) => {
      if (kind === 'lake' && Math.hypot(dx, dz) < 14) return
      const size = 0.85 + ((i * 37 + r * 11 + c * 17) % 40) / 100
      items.push({ model: 'tree', x: cx + dx, z: cz + dz, rot: i * 1.7, scale: size })
      items.push({ model: 'tree_far', x: cx + dx, z: cz + dz, rot: i * 1.7, scale: size })
    })
    if (park) for (const [dx, dz, a] of [[-3, 14, Math.PI], [5, 14, Math.PI], [14, 1, -Math.PI / 2]]) items.push({ model: 'bench', x: cx + dx, z: cz + dz, rot: a })
    items.push({ model: 'citizen', x: cx + 14, z: cz + 21, rot: 0.6 }, { model: 'citizen', x: cx - 5, z: cz + 21.2, rot: 2.4 })
  }))
  POLES.forEach((p) => items.push({
    model: 'streetlight', x: p.x, z: p.z,
    pick: { kind: 'asset', infra: 'streetlight', id: p.id, label: INFRA_LABELS.streetlight },
  }))
  // Parked, not driving: moving traffic would look like tracked vehicles.
  ROAD_LINES.forEach((line, i) => SPAN.forEach((s) => {
    if ((i + s) % 2 === 0) items.push({ model: 'car', x: s * PITCH + 4, z: line + 4.7, rot: Math.PI / 2 })
    else items.push({ model: 'car', x: line - 4.7, z: s * PITCH - 6 })
  }))
  return items
}

function sitePlacements(state: CityState) {
  const items: Placement[] = []
  for (const p of state.placed) {
    if (!p.hasArea || ['RESOLVED', 'CLOSED'].includes(p.record.status)) continue
    const { problem, vehicle } = SITE_PROPS[p.infra]
    const along = p.anchor.axis === 'x'
    const at = (forward: number, side: number): Point => (along ? { x: p.x + forward, z: p.z + side } : { x: p.x + side, z: p.z + forward })
    const facing = along ? Math.PI / 2 : 0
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
  motion: boolean
  onPick: (pick: Pick) => void
  onFrame: (project: (x: number, y: number, z: number) => { x: number; y: number; visible: boolean }) => void
  onReady: () => void
  onLost: () => void
}) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' })
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.75))
  renderer.shadowMap.enabled = true
  renderer.shadowMap.type = THREE.PCFShadowMap
  // The city is still, so shadows are drawn again only when an object is added or removed.
  renderer.shadowMap.autoUpdate = false
  renderer.toneMapping = THREE.ACESFilmicToneMapping
  renderer.toneMappingExposure = 1.02
  const canvas = renderer.domElement
  canvas.style.cssText = 'display:block;width:100%;height:100%;touch-action:none;outline:none'
  canvas.setAttribute('aria-hidden', 'true')
  container.prepend(canvas)

  const scene = new THREE.Scene()
  scene.background = new THREE.Color(0xdcecf8)
  scene.fog = new THREE.Fog(0xdcecf8, 300, 620)
  const pmrem = new THREE.PMREMGenerator(renderer)
  const room = new RoomEnvironment()
  const environment = pmrem.fromScene(room, 0.04)
  scene.environment = environment.texture
  scene.environmentIntensity = 0.38
  room.dispose()
  pmrem.dispose()

  const camera = new THREE.PerspectiveCamera(34, 1, 1, 900)
  camera.position.copy(OVERVIEW.position)
  const controls = new OrbitControls(camera, canvas)
  controls.target.copy(OVERVIEW.target)
  controls.enableDamping = options.motion
  controls.dampingFactor = 0.09
  controls.minDistance = 18
  controls.maxDistance = 330
  controls.maxPolarAngle = 1.42
  controls.screenSpacePanning = false

  scene.add(new THREE.HemisphereLight(0xf4faff, 0xa9b8a4, 0.75))
  const sun = new THREE.DirectionalLight(0xfff1dc, 3.1)
  sun.position.set(95, 150, 70)
  sun.castShadow = true
  sun.shadow.mapSize.set(2048, 2048)
  sun.shadow.bias = -0.0006
  sun.shadow.normalBias = 0.35
  Object.assign(sun.shadow.camera, { left: -175, right: 175, top: 175, bottom: -175, near: 10, far: 360 })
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
      matrix.compose(new THREE.Vector3(p.x, p.y ?? 0.32, p.z), quaternion, new THREE.Vector3().setScalar(p.scale ?? 1))
      mesh.setMatrixAt(i, matrix)
      if (TINTED.has(p.model) && material === shared.matte) mesh.setColorAt(i, TINTS[Math.abs(Math.round(p.x * 3 + p.z * 7)) % TINTS.length])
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

  // --- Ground, blocks, roads and buried networks -----------------------------------------
  const ground = new THREE.Group()
  scene.add(ground)
  const box = own(new THREE.BoxGeometry(1, 1, 1))
  const slab = (color: number, items: { x: number; z: number; w: number; d: number }[], y: number, h: number, pick?: (i: number) => Pick) => {
    const mesh = new THREE.InstancedMesh(box, standard(color), items.length)
    items.forEach((r, i) => mesh.setMatrixAt(i, matrix.makeScale(r.w, h, r.d).setPosition(r.x, y, r.z)))
    mesh.receiveShadow = true
    mesh.computeBoundingSphere()
    if (pick) { mesh.userData.picks = items.map((_, i) => pick(i)); pickable.push(mesh) }
    ground.add(mesh)
    return mesh
  }
  slab(0xc9dcc4, [{ x: 0, z: 0, w: 1300, d: 1300 }], -0.62, 1)
  const roadRects = [
    ...ROAD_LINES.flatMap((line, i) => SPAN.map((s) => ({ id: `ROAD-x${i + 1}-${s + 3}`, x: s * PITCH, z: line, w: PITCH, d: ROAD }))),
    ...ROAD_LINES.flatMap((line, i) => SPAN.map((s) => ({ id: `ROAD-z${i + 1}-${s + 3}`, x: line, z: s * PITCH, w: ROAD, d: PITCH - ROAD }))),
  ]
  const road = slab(0x8794a0, roadRects, 0, 0.12, (i) => ({ kind: 'asset', infra: 'road', id: roadRects[i].id, label: INFRA_LABELS.road }))
  slab(0x8794a0, ROAD_LINES.map((z) => ({ x: 140, z, w: ROAD, d: ROAD })), 0.005, 0.12)
  slab(0x8794a0, ROAD_LINES.map((z) => ({ x: -140, z, w: ROAD, d: ROAD })), 0.005, 0.12)
  const cells = BLOCKS.flatMap((row, r) => row.map((kind, c) => ({ kind, x: (c - 2) * PITCH, z: (r - 2) * PITCH })))
  slab(0xd9e1e7, cells.map((c) => ({ x: c.x, z: c.z, w: BLOCK, d: BLOCK })), 0.16, 0.3)
  const inner = (test: (k: string) => boolean) => cells.filter((c) => test(c.kind)).map((c) => ({ x: c.x, z: c.z, w: BLOCK - 7, d: BLOCK - 7 }))
  slab(0x9fcb95, inner((k) => k === 'park' || k === 'lake'), 0.19, 0.3)
  slab(0xbfd8b4, inner((k) => k === 'houses'), 0.185, 0.3)
  slab(0xe7ebee, inner((k) => !['park', 'lake', 'houses'].includes(k)), 0.185, 0.3)
  // Park paths
  slab(0xe4dccb, cells.filter((c) => c.kind === 'park').flatMap((c) => [{ x: c.x, z: c.z, w: 37, d: 2.4 }, { x: c.x, z: c.z, w: 2.4, d: 37 }]), 0.2, 0.3)

  const dashes: { x: number; z: number; w: number; d: number }[] = []
  const stripes: typeof dashes = []
  for (const line of ROAD_LINES) for (const s of SPAN) {
    for (let k = -4; k <= 4; k += 1) {
      dashes.push({ x: s * PITCH + k * 4.6, z: line, w: 2.2, d: 0.18 }, { x: line, z: s * PITCH + k * 4.6, w: 0.18, d: 2.2 })
    }
    for (let k = -4; k <= 4; k += 1) for (const side of [-20.4, 20.4]) {
      stripes.push({ x: s * PITCH + side, z: line + k * 1.15, w: 2.4, d: 0.5 }, { x: line + k * 1.15, z: s * PITCH + side, w: 0.5, d: 2.4 })
    }
  }
  slab(0xf4f8fb, dashes, 0.065, 0.02)
  slab(0xf4f8fb, stripes, 0.066, 0.02)

  const water = own(new THREE.MeshStandardMaterial({ color: 0x6fbde6, roughness: 0.08, metalness: 0.2, envMapIntensity: 1.5 }))
  for (const c of cells.filter((cell) => cell.kind === 'lake')) {
    const lake = new THREE.Mesh(own(new THREE.CircleGeometry(12.5, 40)), water)
    lake.rotation.x = -Math.PI / 2
    lake.scale.set(1.1, 0.9, 1)
    lake.position.set(c.x, 0.37, c.z)
    ground.add(lake)
  }

  const buried = new THREE.Group()
  buried.visible = false
  scene.add(buried)
  const pipe = own(new THREE.CylinderGeometry(1, 1, 1, 12).rotateZ(Math.PI / 2))
  function network(kind: 'water' | 'drainage', radius: number, y: number, axis: 'x' | 'z', offset: number) {
    const material = standard(new THREE.Color(INFRA_COLORS[kind]).getHex(), { roughness: 0.4, metalness: 0.3 })
    const list = ROAD_LINES.flatMap((line, i) => SPAN.map((s) => ({ id: `${kind === 'water' ? 'WATER' : 'DRAIN'}-${axis}${i + 1}-${s + 3}`, along: s * PITCH, across: line + offset })))
    const mesh = new THREE.InstancedMesh(pipe, material, list.length)
    list.forEach((p, i) => {
      quaternion.setFromAxisAngle(up, axis === 'x' ? 0 : Math.PI / 2)
      const position = axis === 'x' ? new THREE.Vector3(p.along, y, p.across) : new THREE.Vector3(p.across, y, p.along)
      mesh.setMatrixAt(i, matrix.compose(position, quaternion, new THREE.Vector3(PITCH - 0.6, radius, radius)))
    })
    mesh.renderOrder = 2
    mesh.computeBoundingSphere()
    mesh.userData.picks = list.map((p): Pick => ({ kind: 'asset', infra: kind, id: p.id, label: INFRA_LABELS[kind] }))
    mesh.userData.buried = true
    pickable.push(mesh)
    buried.add(mesh)
  }
  network('water', 0.75, -1.6, 'x', 2.6)
  network('drainage', 1.15, -3.4, 'z', 2.6)

  const power = new THREE.Group()
  power.visible = false
  scene.add(power)
  {
    const points: THREE.Vector3[] = []
    for (const line of ROAD_LINES) {
      const row = POLES.filter((p) => Math.abs(p.z - (line - 7.2)) < 0.1).sort((a, b) => a.x - b.x)
      for (let i = 1; i < row.length; i += 1) for (let k = 0; k < 6; k += 1) {
        const sag = (t: number) => new THREE.Vector3(THREE.MathUtils.lerp(row[i - 1].x, row[i].x, t), 8.2 - Math.sin(t * Math.PI) * 0.9, row[i].z)
        points.push(sag(k / 6), sag((k + 1) / 6))
      }
    }
    power.add(new THREE.LineSegments(own(new THREE.BufferGeometry().setFromPoints(points)), own(new THREE.LineBasicMaterial({ color: 0x7a5a00 }))))
  }

  // --- Models ----------------------------------------------------------------------------
  const city = new THREE.Group()
  const nearDetail = new THREE.Group()
  const farDetail = new THREE.Group()
  const sites = new THREE.Group()
  const overlay = new THREE.Group()
  const links = new THREE.Group()
  const effects = new THREE.Group()
  scene.add(city, nearDetail, farDetail, sites, overlay, links, effects)

  const NO_SHADOW = new Set(['bench', 'cone', 'citizen', 'tree_far', 'pothole'])
  function place(parent: THREE.Object3D, parts: Map<string, Parts>, items: Placement[], split: boolean) {
    const groups = new Map<string, Placement[]>()
    for (const item of items) {
      // One batch per quarter of the city, so batches outside the view are culled.
      const quarter = split ? `${item.x < 0 ? 'w' : 'e'}${item.z < 0 ? 'n' : 's'}` : ''
      const key = `${item.model}|${quarter}`
      groups.set(key, [...(groups.get(key) ?? []), item])
    }
    for (const [key, list] of groups) {
      const model = key.split('|')[0]
      for (const part of parts.get(model) ?? []) instanced(parent, part.geometry, shared[part.material] ?? shared.matte, list, !NO_SHADOW.has(model))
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

  let parts: Map<string, Parts> | null = null
  let state: CityState | null = null
  let siteKey = ''
  let motion = options.motion
  let disposed = false
  let dirty = true
  const requestShadows = () => { renderer.shadowMap.needsUpdate = true; dirty = true }

  void loadLibrary().then((loaded) => {
    if (disposed) return
    parts = loaded
    const all = cityPlacements()
    const near = new Set(['tree', 'bench', 'citizen'])
    place(city, loaded, all.filter((p) => !near.has(p.model) && p.model !== 'tree_far'), true)
    place(nearDetail, loaded, all.filter((p) => near.has(p.model)), true)
    place(farDetail, loaded, all.filter((p) => p.model === 'tree_far'), true)
    if (state) update(state)
    requestShadows()
    options.onReady()
  }).catch(() => { if (!disposed) options.onLost() })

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
    const ring = temp(overlay, new THREE.RingGeometry(5.6, 6.4, 48), flat(color, 0.9), [p.x, 0.42, p.z], [-Math.PI / 2, 0, 0])
    pulses.push(ring)
    if (!p.hasArea) return
    const segment = Math.round((p.anchor.axis === 'x' ? p.anchor.x : p.anchor.z) / PITCH) * PITCH
    if (p.infra === 'water' || p.infra === 'drainage') {
      const alongX = p.anchor.axis === 'x'
      const tube = new THREE.CylinderGeometry(p.infra === 'water' ? 0.95 : 1.35, p.infra === 'water' ? 0.95 : 1.35, PITCH - 1, 16)
      const y = p.infra === 'water' ? -1.6 : -3.4
      temp(overlay, tube, flat(color, 0.85), alongX ? [segment, y, p.anchor.z] : [p.anchor.x, y, segment], alongX ? [0, 0, Math.PI / 2] : [Math.PI / 2, 0, 0])
    }
    if (p.infra === 'road' || p.infra === 'water' || p.infra === 'drainage') {
      const alongX = p.anchor.axis === 'x'
      const line = ROAD_LINES.reduce((a, b) => (Math.abs(b - (alongX ? p.anchor.z : p.anchor.x)) < Math.abs(a - (alongX ? p.anchor.z : p.anchor.x)) ? b : a))
      temp(overlay, new THREE.PlaneGeometry(alongX ? BLOCK : ROAD, alongX ? ROAD : BLOCK), flat(color, p.infra === 'road' ? 0.38 : 0.16), alongX ? [segment, 0.09, line] : [line, 0.09, segment], [-Math.PI / 2, 0, 0])
    }
    if (p.infra === 'streetlight') {
      temp(overlay, new THREE.ConeGeometry(4.2, 8.2, 32, 1, true), flat('#ffd666', 0.28), [p.x, 4.5, p.z + 2.3])
      const wire = new THREE.CylinderGeometry(0.09, 0.09, 56, 6)
      temp(overlay, wire, flat(color, 0.95), [p.x, 8.1, p.z], [0, 0, Math.PI / 2])
    }
    if (['environment', 'sanitation', 'animal', 'facility'].includes(p.infra)) {
      temp(overlay, new THREE.CircleGeometry(9, 48), flat(color, 0.16), [p.x, 0.4, p.z], [-Math.PI / 2, 0, 0])
    }
  }

  const nearestRoad = (v: number) => ROAD_LINES.reduce((a, b) => (Math.abs(b - v) < Math.abs(a - v) ? b : a))
  /** A path that follows the drawn roads. It is an illustration, not navigation or GPS. */
  function route(from: Point, to: Point, color: string, opacity: number) {
    const rz = nearestRoad(from.z)
    const rx = nearestRoad(to.x)
    const corners: Point[] = [from, { x: from.x, z: rz }, { x: rx, z: rz }, { x: rx, z: to.z }, to]
    for (let i = 1; i < corners.length; i += 1) {
      const a = corners[i - 1]
      const b = corners[i]
      const length = Math.hypot(b.x - a.x, b.z - a.z)
      if (length < 0.5) continue
      const horizontal = Math.abs(b.x - a.x) > Math.abs(b.z - a.z)
      temp(links, new THREE.PlaneGeometry(horizontal ? length + 1.1 : 1.1, horizontal ? 1.1 : length + 1.1), flat(color, opacity),
        [(a.x + b.x) / 2, 0.38, (a.z + b.z) / 2], [-Math.PI / 2, 0, 0])
    }
  }
  const arcOf = (from: Point, to: Point, base = 9) => {
    const lift = base + Math.hypot(to.x - from.x, to.z - from.z) * 0.3
    return new THREE.QuadraticBezierCurve3(
      new THREE.Vector3(from.x, base, from.z), new THREE.Vector3((from.x + to.x) / 2, base + lift, (from.z + to.z) / 2), new THREE.Vector3(to.x, 1.5, to.z),
    )
  }
  const departmentPoint = (p: PlacedCase): Point => state?.departments.find((d) => d.id === p.record.department_id) ?? HALL

  function drawLinks(next: CityState) {
    clear(links)
    const chosen = next.placed.filter((p) => p.record.grievance_id === next.selectedId)
    // shortcut: twelve links in the city view, raise if officers ask to see more at once
    const listed = (test: (p: PlacedCase) => boolean) => (chosen.length ? chosen.filter(test) : next.placed.filter(test).slice(0, 12))
    if (next.layers.routes) {
      for (const p of listed((c) => c.hasArea && Boolean(c.record.contractor?.work_order_id))) {
        route(departmentPoint(p), p, INFRA_COLORS[p.infra], chosen.length ? 0.85 : 0.4)
      }
    }
    if (next.layers.communications) {
      for (const p of listed((c) => c.record.recent_events.some((e) => e.category === 'communication'))) {
        const last = p.record.recent_events.filter((e) => e.category === 'communication').at(-1)
        const delivery = (last?.delivery_status ?? '').toUpperCase()
        const color = delivery === 'DELIVERED' ? '#2f8a4e' : /FAIL|NOT_CONFIGURED/.test(delivery) ? '#c0392f' : '#c98311'
        temp(links, new THREE.TubeGeometry(arcOf(HALL, p, 14), 28, chosen.length ? 0.34 : 0.2, 6), flat(color, chosen.length ? 0.85 : 0.5), [0, 0, 0])
      }
    }
  }

  const groundMaterials = [...new Set(ground.children.map((m) => (m as THREE.Mesh).material as THREE.MeshStandardMaterial))]
  function update(next: CityState) {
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
    const reveal = next.layers.underground || Boolean(selected?.hasArea && ['water', 'drainage'].includes(selected.infra))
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
      const mesh = temp(effects, new THREE.RingGeometry(0.82, 1, 48), material, [at.x, 0.6, at.z], [-Math.PI / 2, 0, 0])
      gsap.timeline({ delay, onComplete: finish, onCompleteParams: [mesh] })
        .set(material, { opacity: 0.95 })
        .fromTo(mesh.scale, { x: 1, y: 1 }, { x: size, y: size, duration: 1.3, ease: 'power2.out' }, 0)
        .to(material, { opacity: 0, duration: 0.7 }, 0.6)
    }
    if (visual.motion === 'send' || visual.motion === 'arrive') {
      const curve = arcOf(visual.origin === 'department' ? departmentPoint(p) : HALL, p, 14)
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
    const from = center.clone().setY(1.5)
    const probe = new THREE.Raycaster(from, undefined, 0.5, reach * 1.2)
    let fallback: THREE.Vector3 | null = null
    for (const height of [0.75, 1.35]) for (let i = 0; i < 12; i += 1) {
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
    const bounds = new THREE.Box3().setFromPoints(points.map((p) => new THREE.Vector3(p.x, 0, p.z)))
    const center = bounds.getCenter(new THREE.Vector3())
    const reach = Math.max(46, bounds.getSize(new THREE.Vector3()).length() * 1.7)
    fly(center, center.clone().add(clearView(center, reach)))
  }
  const overviewPosition = () => OVERVIEW.position.clone().multiplyScalar(Math.max(1, 1.5 / camera.aspect))
  const reset = () => fly(OVERVIEW.target, overviewPosition())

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
    const targets = pickable.filter((o) => (o.userData.buried ? buried.visible : true) && o.parent?.visible)
    const hits = raycaster.intersectObjects(targets, false)
    // A revealed pipe lies below the see-through road, so it wins over the road above it.
    const hit = hits.find((h) => h.object.userData.buried && hits[0].object === road) ?? hits[0]
    const chosen = hit?.instanceId === undefined ? undefined : (hit.object.userData.picks as (Pick | undefined)[])[hit.instanceId]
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
    if (!framed) { framed = true; camera.position.copy(overviewPosition()) }
    dirty = true
  })
  resizer.observe(container)

  const projected = new THREE.Vector3()
  const project = (x: number, y: number, z: number) => {
    projected.set(x, y, z).project(camera)
    return {
      x: (projected.x + 1) * 0.5 * container.clientWidth,
      y: (1 - projected.y) * 0.5 * container.clientHeight,
      visible: projected.z < 1 && Math.abs(projected.x) < 1.05 && Math.abs(projected.y) < 1.05,
    }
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
    const near = camera.position.distanceTo(controls.target) < NEAR_DETAIL
    if (nearDetail.visible !== near) { nearDetail.visible = near; farDetail.visible = !near; renderer.shadowMap.needsUpdate = true }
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
      for (const group of [sites, overlay, links, effects, city, nearDetail, farDetail]) clear(group)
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
export const CITY_EXTENT = CITY_HALF
