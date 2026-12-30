import * as THREE from 'three'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js'
import city from './city.json'
import { CHAPTER_STATES, viewAt, type SceneState } from './storyTimeline'

/**
 * Nanded and the Godavari as a paper model in metres: +X is east, +Z is south. Outlines, heights,
 * streets and the river are mapped data (OpenStreetMap, Overture: public/city/nanded-CREDITS.txt).
 * Street lights, windows, roof tanks and tree sizes are illustrative.
 */
const PARAPET = 0.9
const RAISE = 1.5 // Heights are raised a little, or a 6 m house disappears in a 2 km view.
const ROUTE = city.route
const END = { x: ROUTE[ROUTE.length - 2], z: ROUTE[ROUTE.length - 1] }
/** The street light of the example report stands north of the street, its arm reaches over it. */
export const LAMP = { x: END.x, z: END.z - 4.4 }

const DAY = { air: 0xf0f8ff, sun: 0xfff0dc, sunPower: 2.7, sky: 0xeaf4ff, earth: 0xb4cfe6, skyPower: 1.7 }
const NIGHT = { air: 0x0d1d2e, sun: 0x7fa6d6, sunPower: 0.5, sky: 0x5f8cba, earth: 0x14263a, skyPower: 0.5 }

/** Clay colours, so that the light of day and night does the rest. */
const PAPER = { ground: 0xcfe1f2, road: 0xffffff, water: 0x6fb0cf, house: 0xffffff, tree: 0x86a894, tank: 0x43525f, pole: 0x6c8299 }

/** Mostly white paper, some pale blue and cream. */
const TINTS = [[0.97, 0.985, 1], [1, 1, 1], [0.86, 0.93, 1], [0.97, 0.985, 1], [1, 0.95, 0.87], [0.93, 0.97, 1], [0.72, 0.85, 0.95]]

const flat = (material: THREE.Material, y: number, shapes: THREE.Shape[]) => {
  const mesh = new THREE.Mesh(new THREE.ShapeGeometry(shapes), material)
  mesh.rotation.x = Math.PI / 2
  mesh.position.y = y
  mesh.receiveShadow = true
  return mesh
}
const outline = (p: number[], from = 0) => {
  const points: THREE.Vector2[] = []
  for (let i = from; i < p.length; i += 2) points.push(new THREE.Vector2(p[i], p[i + 1]))
  return points
}

function houses() {
  const position: number[] = []
  const normal: number[] = []
  const tint: number[] = []
  const wall: number[] = [] // windows along the wall, storeys up, a number per house (0 on roofs)
  city.buildings.forEach((b, n) => {
    const h = b[0] * RAISE
    const color = TINTS[(n * 7) % TINTS.length]
    let ring = outline(b, 1)
    if (THREE.ShapeUtils.isClockWise(ring)) ring = ring.reverse()
    ring.forEach((p, i) => {
      const q = ring[(i + 1) % ring.length]
      const length = p.distanceTo(q)
      if (length < 0.5) return
      const [windows, storeys] = [Math.max(1, Math.round(length / 2.8)), Math.max(1, Math.round(h / 4.4))]
      const [nx, nz] = [(q.y - p.y) / length, -(q.x - p.x) / length]
      for (const [c, y] of [[p, 0], [p, h + PARAPET], [q, h + PARAPET], [p, 0], [q, h + PARAPET], [q, 0]] as [THREE.Vector2, number][]) {
        position.push(c.x, y, c.y)
        normal.push(nx, 0, nz)
        tint.push(...color)
        wall.push(c === p ? 0 : windows, y ? (storeys * y) / h : 0, (n % 97) + 1)
      }
    })
    for (const face of THREE.ShapeUtils.triangulateShape(ring, [])) {
      for (const i of [face[0], face[2], face[1]]) {
        position.push(ring[i].x, h, ring[i].y)
        normal.push(0, 1, 0)
        tint.push(...color)
        wall.push(0, 0, 0)
      }
    }
  })
  const geometry = new THREE.BufferGeometry()
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(position, 3))
  geometry.setAttribute('normal', new THREE.Float32BufferAttribute(normal, 3))
  geometry.setAttribute('aTint', new THREE.Float32BufferAttribute(tint, 3))
  geometry.setAttribute('aWall', new THREE.Float32BufferAttribute(wall, 3))
  return geometry
}

function streets() {
  const position: number[] = []
  for (const [w, ...p] of city.roads) {
    for (let i = 2; i < p.length; i += 2) {
      const [ax, az, bx, bz] = [p[i - 2], p[i - 1], p[i], p[i + 1]]
      const d = Math.hypot(bx - ax, bz - az) || 1
      // Each piece is half a width longer, so bends close without a gap.
      const [ux, uz] = [((bx - ax) / d) * (w / 2), ((bz - az) / d) * (w / 2)]
      const [a, b, c, e] = [[ax - ux + uz, az - uz - ux], [ax - ux - uz, az - uz + ux], [bx + ux - uz, bz + uz + ux], [bx + ux + uz, bz + uz - ux]]
      for (const [x, z] of [a, b, c, a, c, e]) position.push(x, 0, z)
    }
  }
  const geometry = new THREE.BufferGeometry()
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(position, 3))
  geometry.setAttribute('normal', new THREE.Float32BufferAttribute(position.map((_, i) => (i % 3 === 1 ? 1 : 0)), 3))
  return geometry
}

/** Illustrative street lights, one every 34 m. `dark` marks those of the example street. */
function lights() {
  const all = [{ ...LAMP, headX: LAMP.x, headZ: LAMP.z + 2.5, dark: 1 }]
  for (const [w, ...p] of city.roads) {
    let left = 17
    for (let i = 2; i < p.length; i += 2) {
      const [ax, az, bx, bz] = [p[i - 2], p[i - 1], p[i], p[i + 1]]
      const d = Math.hypot(bx - ax, bz - az) || 1
      for (; left < d; left += 34) {
        const [x, z] = [ax + ((bx - ax) * left) / d, az + ((bz - az) * left) / d]
        const [sx, sz] = [(bz - az) / d, -(bx - ax) / d]
        const [headX, headZ] = [x + sx * (w / 2 - 1.6), z + sz * (w / 2 - 1.6)]
        if (Math.hypot(headX - LAMP.x, headZ - LAMP.z) < 16) continue
        const dark = Math.abs(z - END.z) < 9 && Math.abs(x - END.x) < 170 ? 1 : 0
        all.push({ x: x + sx * (w / 2 + 0.7), z: z + sz * (w / 2 + 0.7), headX, headZ, dark })
      }
      left -= d
    }
  }
  return all
}

/** A tree crown of a few uneven clumps. */
function crown() {
  const parts = [[0, 3.3, 0, 2.1], [1.2, 2.6, 0.5, 1.6], [-0.9, 2.5, 0.9, 1.5], [-0.2, 2.7, -1.3, 1.6]].map(([x, y, z, r]) => {
    const g = new THREE.IcosahedronGeometry(r, 0)
    g.rotateY(x * 3).rotateX(z * 2).translate(x, y, z)
    return g
  })
  return mergeGeometries(parts)
}

const GLOW = `
  uniform float uNight; uniform float uLamp; varying float vOn;
  float lampOn(float dark) { return uNight * mix(1.0, uLamp, dark); }`

export interface CityScene {
  /** Draws the next frame if something changed. */
  invalidate: () => void
  /** Pointer position from -1 to 1. */
  point: (x: number, y: number) => void
  resize: () => void
  dispose: () => void
}

export async function createCityScene(canvas: HTMLCanvasElement, state: SceneState, small: boolean): Promise<CityScene> {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' })
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, small ? 1.5 : 1.75))
  renderer.shadowMap.enabled = true
  const scene = new THREE.Scene()
  const air = new THREE.Color(DAY.air)
  scene.background = air
  const fog = new THREE.Fog(DAY.air, 800, 2000)
  scene.fog = fog
  const camera = new THREE.PerspectiveCamera(34, 1, 1, 4000)

  const sky = new THREE.HemisphereLight()
  const sun = new THREE.DirectionalLight()
  sun.position.set(-700, 560, 420)
  sun.castShadow = true
  sun.shadow.mapSize.setScalar(small ? 1024 : 3072)
  Object.assign(sun.shadow.camera, { left: -1150, right: 1150, top: 1150, bottom: -1150, near: 10, far: 2600 })
  sun.shadow.bias = -0.0012
  const lampLight = new THREE.PointLight(0xffc375, 0, 60, 1.6)
  lampLight.position.set(LAMP.x, 8, LAMP.z + 2.6)
  scene.add(sky, sun, lampLight)

  const uNight = { value: 0 }
  const uLamp = { value: 0 }

  const ground = new THREE.Mesh(new THREE.PlaneGeometry(9000, 9000), new THREE.MeshLambertMaterial({ color: PAPER.ground }))
  ground.rotation.x = -Math.PI / 2
  ground.position.y = -0.4
  ground.receiveShadow = true
  const both = { side: THREE.DoubleSide }
  const water = new THREE.MeshLambertMaterial({ color: PAPER.water, ...both })
  water.onBeforeCompile = (shader) => {
    shader.vertexShader = shader.vertexShader.replace('#include <common>', '#include <common>\nvarying vec2 vPlace;').replace('#include <begin_vertex>', '#include <begin_vertex>\nvPlace = position.xy;')
    shader.fragmentShader = shader.fragmentShader.replace('#include <common>', '#include <common>\nvarying vec2 vPlace;').replace('#include <color_fragment>', `#include <color_fragment>
      float wave = vPlace.y * 0.21 + sin(vPlace.x * 0.031) * 2.2 + sin(vPlace.x * 0.011 + vPlace.y * 0.05) * 1.7;
      diffuseColor.rgb += 0.075 * smoothstep(0.55, 1.0, sin(wave)) * smoothstep(-0.2, 0.7, sin(vPlace.x * 0.05 + vPlace.y * 0.6)) * (1.0 - smoothstep(0.3, 1.2, fwidth(wave)));`)
  }
  const waterMesh = flat(water, -0.1, city.water.map((w) => new THREE.Shape(outline(w))))
  scene.add(ground, waterMesh)
  const road = new THREE.Mesh(streets(), new THREE.MeshLambertMaterial({ color: PAPER.road, ...both }))
  road.position.y = 0.12
  road.receiveShadow = true
  scene.add(road)

  const clay = new THREE.MeshLambertMaterial({ color: PAPER.house, ...both })
  clay.onBeforeCompile = (shader) => {
    shader.uniforms.uNight = uNight
    shader.vertexShader = shader.vertexShader
      .replace('#include <common>', '#include <common>\nattribute vec3 aWall; attribute vec3 aTint; varying vec3 vWall; varying vec3 vTint;')
      .replace('#include <begin_vertex>', '#include <begin_vertex>\nvWall = aWall; vTint = aTint;')
    shader.fragmentShader = shader.fragmentShader
      .replace('#include <common>', '#include <common>\nvarying vec3 vWall; varying vec3 vTint; uniform float uNight;')
      .replace('#include <color_fragment>', `#include <color_fragment>
        float pane = 0.0; float lit = 0.0;
        diffuseColor.rgb *= vTint;
        if (vWall.z > 0.5) {
          vec2 grid = vWall.xy;
          vec2 f = fract(grid); vec2 blur = fwidth(grid);
          vec2 box = smoothstep(vec2(0.3, 0.38) - blur, vec2(0.3, 0.38) + blur, f) * (1.0 - smoothstep(vec2(0.7, 0.74) - blur, vec2(0.7, 0.74) + blur, f));
          float far = smoothstep(0.2, 0.7, max(blur.x, blur.y));
          pane = mix(box.x * box.y, 0.14, far);
          float chance = fract(sin(dot(floor(grid) + vWall.z * vec2(1.7, 3.1), vec2(12.9898, 78.233))) * 43758.5453);
          lit = pane * mix(step(0.7, chance) * (0.3 + 1.5 * fract(chance * 37.0)), 0.3, far);
          diffuseColor.rgb *= 1.0 - 0.45 * pane;
          // A thin line between two storeys.
          diffuseColor.rgb *= 1.0 - 0.1 * (1.0 - far) * (1.0 - smoothstep(0.03, 0.05 + blur.y, f.y));
          diffuseColor.rgb *= 0.86 + 0.14 * smoothstep(0.0, 1.7, vWall.y);
        }`)
      .replace('#include <emissivemap_fragment>', '#include <emissivemap_fragment>\ntotalEmissiveRadiance += vec3(1.0, 0.72, 0.42) * lit * uNight * 0.62;')
  }
  const houseMesh = new THREE.Mesh(houses(), clay)
  houseMesh.castShadow = true
  houseMesh.receiveShadow = true
  scene.add(houseMesh)

  const put = new THREE.Object3D()
  const step = small ? 2 : 1
  const count = Math.floor(city.trees.length / 2 / step)
  const trees = new THREE.InstancedMesh(crown(), new THREE.MeshLambertMaterial({ flatShading: true }), count)
  const leaf = new THREE.Color()
  for (let i = 0; i < count; i += 1) {
    const [x, z] = [city.trees[i * 2 * step], city.trees[i * 2 * step + 1]]
    const chance = ((x * 73 + z * 151) & 63) / 63
    // Trees that the map puts on the example street would hide the light.
    const size = Math.abs(z - END.z) < 9 && Math.abs(x - END.x) < 80 ? 0 : 0.6 + chance * 0.55
    put.position.set(x, 0, z)
    put.rotation.y = chance * 40
    put.scale.set(size, size * (0.85 + ((x & 7) / 7) * 0.4), size)
    put.updateMatrix()
    trees.setMatrixAt(i, put.matrix)
    trees.setColorAt(i, leaf.set(PAPER.tree).offsetHSL((chance - 0.5) * 0.05, 0, ((z & 7) / 7 - 0.5) * 0.12))
  }
  trees.castShadow = true
  scene.add(trees)
  put.rotation.y = 0

  // Water tanks and stair rooms, as on most flat roofs in the city.
  const roofs = city.buildings.filter((b, i) => b.length > 8 && i % (small ? 3 : 1) === 0).map((b) => {
    const ring = outline(b, 1)
    const [x, z] = [ring.reduce((sum, p) => sum + p.x, 0) / ring.length, ring.reduce((sum, p) => sum + p.y, 0) / ring.length]
    const inner = Math.min(...ring.map((p, i) => { const q = ring[(i + 1) % ring.length]; return Math.abs((q.x - p.x) * (p.y - z) - (p.x - x) * (q.y - p.y)) / (p.distanceTo(q) || 1) }))
    const edge = ring[1].clone().sub(ring[0])
    return { x, z, h: b[0] * RAISE, inner, turn: -Math.atan2(edge.y, edge.x) }
  }).filter((roof) => roof.inner > 3)
  const tanks = new THREE.InstancedMesh(new THREE.CylinderGeometry(0.75, 0.75, 1.7, 10).translate(0, 0.85, 0), new THREE.MeshLambertMaterial({ color: PAPER.tank }), roofs.length)
  const rooms = new THREE.InstancedMesh(new THREE.BoxGeometry(2.8, 3, 3.6).translate(0, 1.5, 0), new THREE.MeshLambertMaterial({ color: PAPER.house }), roofs.length)
  roofs.forEach((roof, i) => {
    put.rotation.y = roof.turn
    put.position.set(roof.x, roof.h, roof.z)
    put.updateMatrix()
    rooms.setMatrixAt(i, put.matrix)
    put.position.y += 3
    put.updateMatrix()
    tanks.setMatrixAt(i, put.matrix)
  })
  put.rotation.y = 0
  for (const mesh of [tanks, rooms]) mesh.castShadow = true
  scene.add(tanks, rooms)

  const lamps = lights()
  const poles = new THREE.InstancedMesh(new THREE.CylinderGeometry(0.09, 0.13, 8.4, 5).translate(0, 4.2, 0), new THREE.MeshLambertMaterial({ color: PAPER.pole }), lamps.length - 1)
  const pools = new THREE.InstancedMesh(
    new THREE.PlaneGeometry(1, 1).rotateX(-Math.PI / 2),
    new THREE.ShaderMaterial({
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, polygonOffset: true, polygonOffsetFactor: -2, uniforms: { uNight, uLamp },
      vertexShader: `${GLOW} attribute float aDark; varying vec2 vUv;
        void main() { vUv = uv - 0.5; vec4 p = modelViewMatrix * instanceMatrix * vec4(position, 1.0); vOn = lampOn(aDark) * mix(0.8, 2.0, smoothstep(40.0, 200.0, -p.z)); gl_Position = projectionMatrix * p; }`,
      fragmentShader: `varying vec2 vUv; varying float vOn;
        void main() { float d = 1.0 - min(1.0, length(vUv) * 2.0); gl_FragColor = vec4(vec3(1.0, 0.64, 0.26) * d * d * 0.5 * vOn, 1.0); }`,
    }), lamps.length)
  put.scale.setScalar(1)
  lamps.forEach((l, i) => {
    if (i) {
      put.position.set(l.x, 0, l.z)
      put.updateMatrix()
      poles.setMatrixAt(i - 1, put.matrix)
    }
    put.position.set(l.headX, 0.3, l.headZ)
    put.scale.set(30, 1, 30)
    put.updateMatrix()
    pools.setMatrixAt(i, put.matrix)
    put.scale.setScalar(1)
  })
  const dark = Float32Array.from(lamps, (l) => l.dark)
  pools.geometry.setAttribute('aDark', new THREE.InstancedBufferAttribute(dark, 1))
  const heads = new THREE.BufferGeometry()
  heads.setAttribute('position', new THREE.Float32BufferAttribute(lamps.flatMap((l) => [l.headX, 8.3, l.headZ]), 3))
  heads.setAttribute('aDark', new THREE.BufferAttribute(dark, 1))
  const uPixels = { value: 1 }
  const sparks = new THREE.Points(heads, new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, uniforms: { uNight, uLamp, uPixels },
    vertexShader: `${GLOW} attribute float aDark; uniform float uPixels;
      void main() { vec4 p = modelViewMatrix * vec4(position, 1.0); vOn = lampOn(aDark) * mix(1.0, 0.55, smoothstep(500.0, 1700.0, -p.z));
        gl_PointSize = max(2.4, uPixels * 3.4 / -p.z); gl_Position = projectionMatrix * p; }`,
    fragmentShader: `varying float vOn;
      void main() { float d = max(0.0, 1.0 - length(gl_PointCoord - 0.5) * 2.0); gl_FragColor = vec4(mix(vec3(1.0, 0.6, 0.22), vec3(1.0, 0.95, 0.82), d * d) * d * d * 1.5 * vOn, 1.0); }`,
  }))
  scene.add(poles, pools, sparks)

  // The way of the repair truck, along the real streets.
  const corners: THREE.Vector3[] = []
  for (let i = 0; i < ROUTE.length; i += 2) corners.push(new THREE.Vector3(ROUTE[i], 0.5, ROUTE[i + 1]))
  const way = new THREE.CatmullRomCurve3(corners, false, 'centripetal')
  const steps = 260
  const ribbon: number[] = []
  const along: number[] = []
  const index: number[] = []
  const [at, dir] = [new THREE.Vector3(), new THREE.Vector3()]
  for (let i = 0; i <= steps; i += 1) {
    way.getPointAt(i / steps, at)
    way.getTangentAt(i / steps, dir)
    for (const side of [-1.5, 1.5]) ribbon.push(at.x - dir.z * side, 0.5, at.z + dir.x * side)
    along.push(i / steps, i / steps)
    if (i) index.push(i * 2 - 2, i * 2 - 1, i * 2, i * 2 - 1, i * 2 + 1, i * 2)
  }
  const wayGeometry = new THREE.BufferGeometry().setIndex(index)
  wayGeometry.setAttribute('position', new THREE.Float32BufferAttribute(ribbon, 3))
  wayGeometry.setAttribute('aAlong', new THREE.Float32BufferAttribute(along, 1))
  const uWay = { value: new THREE.Vector2() } // drawn up to, already driven
  const wayMesh = new THREE.Mesh(wayGeometry, new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, side: THREE.DoubleSide, uniforms: { uWay },
    vertexShader: 'attribute float aAlong; varying float vAlong; void main() { vAlong = aAlong; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: 'uniform vec2 uWay; varying float vAlong; void main() { if (vAlong > uWay.x || vAlong < uWay.y) discard; gl_FragColor = vec4(0.54, 0.83, 0.94, 0.95); }',
  }))
  scene.add(wayMesh)

  // The place of the report: a thin line that stands on a ring.
  const markColor = { open: new THREE.Color(0xffb84d), solved: new THREE.Color(0x7be0a3) }
  const markMaterial = new THREE.MeshBasicMaterial({ color: markColor.open.clone(), fog: false, transparent: true, side: THREE.DoubleSide, depthTest: false })
  const mark = new THREE.Group()
  const ring = new THREE.Mesh(new THREE.RingGeometry(3.1, 3.55, 64).rotateX(-Math.PI / 2), markMaterial)
  const disc = new THREE.Mesh(new THREE.CircleGeometry(3.1, 64).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({ color: markColor.open.clone(), fog: false, transparent: true, opacity: 0.18, depthTest: false }))
  const stem = new THREE.Mesh(new THREE.CylinderGeometry(0.07, 0.07, 1, 6).translate(0, 0.5, 0), markMaterial)
  const tip = new THREE.Mesh(new THREE.SphereGeometry(0.55, 24, 16), markMaterial)
  mark.add(disc, ring, stem, tip)
  // The sign stays readable when a house stands in front of it.
  mark.children.forEach((part, i) => { part.renderOrder = 10 + i })
  mark.position.set(LAMP.x, 0.7, LAMP.z + 2.8)
  scene.add(mark)

  const loader = new GLTFLoader()
  const [lampModel, truck] = await Promise.all(['streetlight', 'bucket_truck'].map((name) => loader.loadAsync(`/city/${name}.glb`).then((gltf) => gltf.scene)))
  lampModel.position.set(LAMP.x, 0, LAMP.z)
  // The light of its two headlamps on the street.
  const beam = new THREE.Mesh(new THREE.PlaneGeometry(9, 20).rotateX(-Math.PI / 2).translate(0, 0.35, 13), new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, uniforms: { uNight },
    vertexShader: 'varying vec2 vUv; void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: 'varying vec2 vUv; uniform float uNight; void main() { float far = vUv.y; float side = abs(vUv.x - 0.5) * 2.0; float w = mix(1.0, 0.25, far); gl_FragColor = vec4(vec3(1.0, 0.9, 0.7) * smoothstep(w, 0.0, side) * far * far * 0.75 * uNight, 1.0); }',
  }))
  truck.add(beam)
  scene.add(lampModel, truck)

  renderer.shadowMap.autoUpdate = false
  renderer.shadowMap.needsUpdate = true

  const mix = (a: number, b: number, t: number) => a + (b - a) * t
  const [dayColor, nightColor] = [new THREE.Color(), new THREE.Color()]
  const blend = (into: THREE.Color, day: number, night: number, t: number) => into.copy(dayColor.set(day)).lerp(nightColor.set(night), t)
  const target = new THREE.Vector3()
  const pointer = { x: 0, y: 0, toX: 0, toY: 0 }
  let [width, height] = [1, 1]

  function draw() {
    const n = state.night
    blend(air, DAY.air, NIGHT.air, n)
    fog.color.copy(air)
    blend(sky.color, DAY.sky, NIGHT.sky, n)
    blend(sky.groundColor, DAY.earth, NIGHT.earth, n)
    sky.intensity = mix(DAY.skyPower, NIGHT.skyPower, n)
    blend(sun.color, DAY.sun, NIGHT.sun, n)
    sun.intensity = mix(DAY.sunPower, NIGHT.sunPower, n)
    uNight.value = n
    uLamp.value = state.lamp
    lampLight.intensity = 95 * state.lamp * n

    const portrait = width < height
    const view = state.view ?? viewAt(state.at)
    const distance = view.distance * (portrait ? 1.12 : 1)
    const [turn, tilt] = [((view.turn + pointer.x * 3) * Math.PI) / 180, ((view.tilt + pointer.y * 1.6 + state.intro * 16) * Math.PI) / 180]
    target.set(LAMP.x + view.east * view.distance, 2, END.z + view.south * view.distance)
    camera.position.set(Math.sin(turn) * Math.cos(tilt), Math.sin(tilt), Math.cos(turn) * Math.cos(tilt)).multiplyScalar(distance).add(target)
    camera.lookAt(target)
    camera.fov = portrait ? 44 : 34
    camera.setViewOffset(width, height, portrait ? 0 : -view.shift * width, (portrait ? view.tall : view.lift) * height, width, height)
    fog.near = distance * 0.85
    fog.far = distance * 1.5 + 420
    uPixels.value = (renderer.getPixelRatio() * height) / (2 * Math.tan((camera.fov * Math.PI) / 360))

    const size = Math.max(1, distance / 170)
    mark.visible = state.pin > 0.001
    mark.scale.setScalar(size)
    stem.scale.y = 13 * state.pin
    tip.position.y = 13 * state.pin
    ring.scale.setScalar(2 - state.pin)
    markMaterial.opacity = state.pin
    markMaterial.color.lerpColors(markColor.open, markColor.solved, state.solved)
    ;(disc.material as THREE.MeshBasicMaterial).color.copy(markMaterial.color)

    uWay.value.set(state.route, state.truck)
    wayMesh.visible = state.route > state.truck
    truck.visible = state.truck > 0
    way.getPointAt(Math.min(0.988, state.truck * 0.995), at)
    way.getTangentAt(Math.min(0.988, state.truck * 0.995), dir)
    truck.position.set(at.x - dir.z * -1.1, 0.15, at.z + dir.x * -1.1)
    truck.rotation.y = Math.atan2(dir.x, dir.z)
    renderer.render(scene, camera)
  }

  let frame = 0
  let last = 0
  let slow = 0
  function tick(now: number) {
    frame = 0
    const [dx, dy] = [pointer.toX - pointer.x, pointer.toY - pointer.y]
    pointer.x += dx * 0.07
    pointer.y += dy * 0.07
    draw()
    // Twenty slow frames in a row: draw fewer pixels from now on.
    slow = now - last > 24 && now - last < 200 ? slow + 1 : 0
    last = now
    if (slow > 20 && renderer.getPixelRatio() > 1) {
      renderer.setPixelRatio(1)
      slow = 0
    }
    if (Math.abs(dx) + Math.abs(dy) > 0.002) invalidate()
  }
  function invalidate() {
    if (!frame) frame = requestAnimationFrame(tick)
  }
  function resize() {
    const box = canvas.parentElement as HTMLElement
    width = box.clientWidth || 1
    height = box.clientHeight || 1
    camera.aspect = width / height
    renderer.setSize(width, height, false)
    // At once, because a new size empties the canvas.
    draw()
  }
  // One hidden picture with everything in it. Otherwise the story stops for a moment when the truck first appears.
  const start = { ...state }
  Object.assign(state, CHAPTER_STATES[3], { truck: 0.98, lamp: 1 })
  resize()
  Object.assign(state, start)
  draw()

  return {
    invalidate,
    point(x, y) {
      pointer.toX = x
      pointer.toY = y
      invalidate()
    },
    resize,
    dispose() {
      cancelAnimationFrame(frame)
      scene.traverse((o) => {
        if (!(o instanceof THREE.Mesh || o instanceof THREE.Points)) return
        o.geometry.dispose()
        for (const m of [o.material].flat() as THREE.Material[]) m.dispose()
      })
      sun.shadow.dispose()
      renderer.dispose()
    },
  }
}
