// Builds the LokSuno street objects as GLB. Run: node scripts/build-city-assets.mjs
// Streets, buildings and the shrine come from build-nanded-city.mjs.
// One unit is one metre and every model faces +Z.
import { mkdirSync, writeFileSync } from 'node:fs'
import * as THREE from 'three'
import { GLTFExporter } from 'three/examples/jsm/exporters/GLTFExporter.js'
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js'
import { mergeGeometries, mergeVertices } from 'three/examples/jsm/utils/BufferGeometryUtils.js'

// GLTFExporter reads its binary chunks through FileReader, which Node does not provide.
globalThis.FileReader = class {
  readAsArrayBuffer(blob) {
    void blob.arrayBuffer().then((buffer) => {
      this.result = buffer
      this.onloadend?.()
    })
  }
}

const OUT = new URL('../public/city/', import.meta.url)
mkdirSync(OUT, { recursive: true })

const C = {
  wall: 0xf3f6f9, wallWarm: 0xf2ece2, wallBlue: 0xdbe9f4, trim: 0xffffff, slab: 0xc9d4de, base: 0xaab8c5,
  roof: 0x7fa3bf, clay: 0xc98f74, door: 0x5c7f99, glass: 0x8ec5e6, dark: 0x33424f, tyre: 0x2b3238,
  steel: 0xb8c4ce, white: 0xfafcfd, blue: 0x2f7fb5, teal: 0x2a8f8a, orange: 0xf08a2c, yellow: 0xf2bd2c,
  green: 0x4f9a5b, leaf: 0x6bb06f, leafDark: 0x4c9160, trunk: 0x8a6a4f, skin: 0xb97f5b, navy: 0x2c4a6b,
  red: 0xd2544b, concrete: 0xd3dae0, soil: 0x9a7b5f, water: 0x55b4e3, cow: 0xe9dfd2, hide: 0x9c7350, lamp: 0xfff2c4,
}
const MATERIALS = {
  matte: { roughness: 0.82, metalness: 0 },
  glass: { roughness: 0.12, metalness: 0.35 },
  metal: { roughness: 0.38, metalness: 0.65 },
  glow: { roughness: 0.4, metalness: 0, emissive: 0xffe7a8, emissiveIntensity: 0.7 },
}

class Kit {
  parts = {}

  add(material, geometry, color, position = [0, 0, 0], rotation = [0, 0, 0], scale = [1, 1, 1]) {
    const g = geometry.index ? geometry.toNonIndexed() : geometry.clone()
    g.applyMatrix4(new THREE.Matrix4().compose(
      new THREE.Vector3(...position),
      new THREE.Quaternion().setFromEuler(new THREE.Euler(...rotation)),
      new THREE.Vector3(...scale),
    ))
    for (const name of Object.keys(g.attributes)) if (name !== 'position' && name !== 'normal') g.deleteAttribute(name)
    const tint = new THREE.Color(color)
    const count = g.attributes.position.count
    const colors = new Float32Array(count * 3)
    for (let i = 0; i < count; i += 1) tint.toArray(colors, i * 3)
    g.setAttribute('color', new THREE.BufferAttribute(colors, 3))
    ;(this.parts[material] ??= []).push(g)
    return this
  }

  box(color, size, position, { r = 0.05, m = 'matte', rot } = {}) {
    const limit = Math.min(...size) / 2 - 0.001
    const g = r > 0 ? new RoundedBoxGeometry(...size, 1, Math.min(r, limit)) : new THREE.BoxGeometry(...size)
    return this.add(m, g, color, position, rot)
  }

  tube(color, top, bottom, height, position, { m = 'matte', rot, n = 14 } = {}) {
    return this.add(m, new THREE.CylinderGeometry(top, bottom, height, n), color, position, rot)
  }

  ball(color, radius, position, { m = 'matte', scale, detail = 2 } = {}) {
    return this.add(m, new THREE.IcosahedronGeometry(radius, detail), color, position, undefined, scale)
  }

  limb(color, radius, length, position, rot) {
    return this.add('matte', new THREE.CapsuleGeometry(radius, length, 3, 8), color, position, rot)
  }

  // Side profile in the ZY plane, extruded across X, so bodies keep a real silhouette.
  profile(color, points, width, position, { m = 'matte', bevel = 0.06 } = {}) {
    const shape = new THREE.Shape(points.map(([z, y]) => new THREE.Vector2(z, y)))
    const g = new THREE.ExtrudeGeometry(shape, {
      depth: width - bevel * 2, bevelEnabled: bevel > 0, bevelSize: bevel, bevelThickness: bevel, bevelSegments: 2,
    })
    g.translate(0, 0, -(width - bevel * 2) / 2)
    g.rotateY(-Math.PI / 2)
    return this.add(m, g, color, position)
  }

  wheels(track, axles, radius, width = 0.28) {
    for (const z of axles) for (const x of [-track / 2, track / 2]) {
      this.tube(C.tyre, radius, radius, width, [x, radius, z], { rot: [0, 0, Math.PI / 2], n: 18 })
      this.tube(C.steel, radius * 0.55, radius * 0.55, width + 0.03, [x, radius, z], { rot: [0, 0, Math.PI / 2], m: 'metal', n: 10 })
    }
    return this
  }

  // Rows of framed windows on the four faces of a W by D block.
  scene() {
    const group = new THREE.Group()
    for (const [name, list] of Object.entries(this.parts)) {
      const mesh = new THREE.Mesh(
        mergeVertices(mergeGeometries(list), 1e-3),
        new THREE.MeshStandardMaterial({ name, vertexColors: true, ...MATERIALS[name] }),
      )
      mesh.name = name
      group.add(mesh)
    }
    return group
  }
}

const models = {
  streetlight(k) {
    k.tube(C.concrete, 0.25, 0.3, 0.5, [0, 0.25, 0])
    k.tube(C.steel, 0.07, 0.12, 7.6, [0, 4, 0], { m: 'metal', n: 10 })
    k.add('metal', new THREE.TubeGeometry(new THREE.QuadraticBezierCurve3(new THREE.Vector3(0, 7.7, 0), new THREE.Vector3(0, 8.6, 0.3), new THREE.Vector3(0, 8.6, 2)), 10, 0.055, 7), C.steel)
    k.box(C.dark, [0.34, 0.13, 0.95], [0, 8.57, 2.3], { m: 'metal' })
    k.box(C.lamp, [0.26, 0.05, 0.75], [0, 8.48, 2.3], { r: 0.02, m: 'glow' })
    k.box(C.steel, [0.26, 0.5, 0.18], [0, 1.4, 0.14], { m: 'metal' })
  },
  tree(k) {
    k.tube(C.trunk, 0.16, 0.3, 2.8, [0, 1.4, 0], { n: 9 })
    for (const [x, z, a] of [[0.4, 0.1, -0.6], [-0.4, -0.1, 0.6]]) k.tube(C.trunk, 0.07, 0.12, 1.4, [x, 2.8, z], { rot: [0, 0, a], n: 7 })
    for (const [r, x, y, z, c] of [[1.5, 0, 4.4, 0, C.leaf], [1.15, 1, 3.8, 0.4, C.leafDark], [1.1, -0.95, 3.9, -0.3, C.leaf], [1, 0.1, 5.3, -0.4, C.leaf], [0.95, -0.2, 3.7, 0.95, C.leafDark]]) {
      k.ball(c, r, [x, y, z], { scale: [1, 0.86, 1] })
    }
  },
  // The same tree with about a tenth of the triangles, shown when the camera is far away.
  tree_far(k) {
    k.tube(C.trunk, 0.18, 0.28, 2.8, [0, 1.4, 0], { n: 5 })
    k.ball(C.leaf, 1.75, [0.1, 4.4, 0], { scale: [1.05, 0.95, 1], detail: 1 })
  },
  fallen_tree(k) {
    k.tube(C.trunk, 0.18, 0.34, 4.4, [0, 0.5, -0.6], { rot: [Math.PI / 2 - 0.05, 0, 0], n: 9 })
    k.ball(C.soil, 0.75, [0, 0.5, -3], { scale: [1, 1, 0.45] })
    for (let i = 0; i < 6; i += 1) k.tube(C.trunk, 0.03, 0.09, 1.1, [Math.sin(i) * 0.6, 0.6 + Math.cos(i) * 0.5, -3.3], { rot: [1.2, 0, i], n: 6 })
    for (const [r, x, y, z, c] of [[1.25, 0, 0.95, 2.2, C.leaf], [1, 0.95, 0.7, 1.7, C.leafDark], [0.95, -0.9, 0.7, 2.6, C.leaf], [0.8, 0.2, 0.7, 3.4, C.leafDark]]) k.ball(c, r, [x, y, z], { scale: [1, 0.75, 1] })
  },
  pickup(k) {
    k.profile(C.white, [[-2.6, 0.5], [2.6, 0.5], [2.65, 1.05], [1.6, 1.2], [0.85, 1.95], [-0.7, 1.95], [-0.8, 1.2], [-2.6, 1.2]], 1.9, [0, 0, 0])
    k.profile(C.glass, [[1.42, 1.25], [0.8, 1.86], [0.15, 1.86], [0.15, 1.25]], 1.93, [0, 0, 0], { m: 'glass', bevel: 0.01 })
    k.profile(C.glass, [[0.03, 1.25], [0.03, 1.86], [-0.6, 1.86], [-0.6, 1.25]], 1.93, [0, 0, 0], { m: 'glass', bevel: 0.01 })
    k.box(C.glass, [1.5, 0.62, 0.05], [0, 1.58, 1.27], { r: 0, m: 'glass', rot: [-0.79, 0, 0] })
    k.box(C.dark, [1.6, 0.1, 1.6], [0, 1.24, -1.7])
    k.box(C.orange, [1.4, 0.5, 0.45], [0, 1.45, -1.1])
    for (const x of [-0.7, 0.7]) k.box(C.steel, [0.08, 0.08, 1.9], [x, 1.98, -1.4], { r: 0, m: 'metal' })
    k.tube(C.blue, 0.13, 0.13, 3.2, [0.4, 2.1, -0.9], { rot: [Math.PI / 2, 0, 0], m: 'metal' })
    k.box(C.dark, [1.95, 0.28, 0.2], [0, 0.6, 2.62]).box(C.dark, [1.95, 0.28, 0.2], [0, 0.6, -2.62])
    for (const x of [-0.7, 0.7]) k.box(C.lamp, [0.36, 0.2, 0.08], [x, 0.92, 2.68], { r: 0.02, m: 'glow' })
    k.box(C.blue, [1.93, 0.16, 3.4], [0, 0.9, -0.6], { r: 0.02 })
    k.box(C.orange, [0.9, 0.14, 0.25], [0, 2.06, 0.1], { m: 'glow' })
    k.wheels(1.72, [1.65, -1.65], 0.42)
  },
  bucket_truck(k) {
    k.box(C.dark, [2, 0.35, 7], [0, 0.9, -0.2])
    k.profile(C.white, [[1.4, 0.8], [3.4, 0.8], [3.4, 1.7], [3, 2.8], [1.4, 2.8]], 2.1, [0, 0, 0])
    k.box(C.glass, [1.8, 0.85, 0.05], [0, 2.2, 3.26], { r: 0, m: 'glass', rot: [-0.35, 0, 0] })
    k.profile(C.glass, [[1.8, 1.75], [3.15, 1.75], [2.85, 2.6], [1.8, 2.6]], 2.13, [0, 0, 0], { m: 'glass', bevel: 0.01 })
    for (const x of [-0.75, 0.75]) k.box(C.white, [0.6, 0.9, 4.2], [x, 1.5, -1.4])
    k.tube(C.yellow, 0.4, 0.5, 0.9, [0, 1.6, -1.2])
    k.box(C.yellow, [0.35, 0.35, 4.6], [0, 3.6, -2.6], { rot: [0.78, 0, 0] })
    k.box(C.yellow, [0.26, 0.26, 4.4], [0, 6.4, -2.4], { rot: [-0.75, 0, 0] })
    k.box(C.white, [1, 1, 1], [0, 8.1, -0.6]).box(C.dark, [0.8, 0.1, 0.8], [0, 8.6, -0.6])
    k.wheels(1.9, [2.3, -2.2], 0.52, 0.32)
    k.box(C.orange, [1.3, 0.14, 0.3], [0, 2.95, 2.2], { m: 'glow' })
  },
  tanker(k) {
    k.box(C.dark, [2, 0.35, 7.4], [0, 0.9, -0.3])
    k.profile(C.blue, [[1.6, 0.8], [3.5, 0.8], [3.5, 1.7], [3.1, 2.8], [1.6, 2.8]], 2.1, [0, 0, 0])
    k.box(C.glass, [1.8, 0.85, 0.05], [0, 2.2, 3.36], { r: 0, m: 'glass', rot: [-0.35, 0, 0] })
    k.profile(C.glass, [[2, 1.75], [3.25, 1.75], [2.95, 2.6], [2, 2.6]], 2.13, [0, 0, 0], { m: 'glass', bevel: 0.01 })
    k.add('metal', new THREE.CapsuleGeometry(1.05, 3.4, 6, 20), C.white, [0, 2.1, -1.4], [Math.PI / 2, 0, 0])
    for (const z of [-3, -1.4, 0.2]) k.add('metal', new THREE.TorusGeometry(1.07, 0.05, 6, 28), C.steel, [0, 2.1, z])
    k.tube(C.steel, 0.35, 0.35, 0.3, [0, 3.2, -1.4], { m: 'metal' })
    k.box(C.blue, [2.14, 0.24, 4], [0, 2.1, -1.4], { r: 0.02 })
    k.wheels(1.9, [2.4, -1.6, -2.8], 0.52, 0.32)
  },
  garbage_truck(k) {
    k.box(C.dark, [2, 0.35, 7.4], [0, 0.9, -0.3])
    k.profile(C.green, [[1.6, 0.8], [3.5, 0.8], [3.5, 1.8], [3.2, 2.9], [1.6, 2.9]], 2.2, [0, 0, 0])
    k.box(C.glass, [1.9, 0.9, 0.05], [0, 2.3, 3.4], { r: 0, m: 'glass', rot: [-0.28, 0, 0] })
    k.profile(C.glass, [[2, 1.85], [3.3, 1.85], [3.05, 2.7], [2, 2.7]], 2.23, [0, 0, 0], { m: 'glass', bevel: 0.01 })
    k.profile(C.white, [[1.4, 1.1], [1.4, 3.3], [-2.7, 3.4], [-3.9, 2.4], [-3.9, 1.1]], 2.3, [0, 0, 0])
    for (let i = 0; i < 6; i += 1) k.box(C.steel, [2.36, 2, 0.1], [0, 2.15, 1 - i * 0.7], { r: 0.02, m: 'metal' })
    k.box(C.green, [2.34, 0.3, 5.1], [0, 1.25, -1.25], { r: 0.02 })
    k.wheels(1.95, [2.4, -1.7, -2.9], 0.52, 0.32)
  },
  excavator(k) {
    for (const x of [-1, 1]) {
      k.profile(C.dark, [[-1.7, 0.1], [1.7, 0.1], [2, 0.5], [1.7, 0.9], [-1.7, 0.9], [-2, 0.5]], 0.6, [x, 0, 0])
      for (let i = -2; i <= 2; i += 1) k.tube(C.steel, 0.26, 0.26, 0.64, [x, 0.5, i * 0.72], { rot: [0, 0, Math.PI / 2], m: 'metal', n: 10 })
    }
    k.tube(C.dark, 0.9, 0.9, 0.35, [0, 1.05, 0])
    k.profile(C.yellow, [[-2.2, 1.2], [1.2, 1.2], [1.2, 1.9], [-0.4, 2.1], [-2.2, 2.4]], 2.3, [0, 0, 0])
    k.profile(C.yellow, [[-0.4, 1.9], [1.2, 1.9], [1.05, 3.3], [-0.4, 3.3]], 1, [-0.6, 0, 0])
    k.profile(C.glass, [[-0.2, 2.1], [1.05, 2.1], [0.93, 3.15], [-0.2, 3.15]], 1.04, [-0.6, 0, 0], { m: 'glass', bevel: 0.01 })
    k.box(C.glass, [0.8, 1.1, 0.05], [-0.6, 2.6, 1.2], { r: 0, m: 'glass', rot: [-0.11, 0, 0] })
    k.box(C.yellow, [0.42, 0.6, 3.6], [0.45, 3.1, 2.3], { rot: [-0.62, 0, 0] })
    k.box(C.yellow, [0.34, 0.45, 2.7], [0.45, 2.95, 4.6], { rot: [0.95, 0, 0] })
    k.tube(C.steel, 0.09, 0.09, 2.2, [0.45, 2.5, 1.8], { rot: [Math.PI / 2 - 0.9, 0, 0], m: 'metal', n: 8 })
    k.profile(C.steel, [[0, 0], [0.9, 0.2], [1, 0.9], [0.2, 1.1]], 1.1, [0.45, 0.9, 4.9], { m: 'metal' })
  },
  van(k) {
    k.profile(C.white, [[-2.7, 0.45], [2.7, 0.45], [2.7, 1.2], [2, 1.5], [1.4, 2.5], [-2.7, 2.5]], 2, [0, 0, 0], { bevel: 0.1 })
    k.box(C.glass, [1.6, 1, 0.05], [0, 2, 1.78], { r: 0, m: 'glass', rot: [-0.54, 0, 0] })
    k.profile(C.glass, [[1.8, 1.5], [1.3, 2.3], [0.5, 2.3], [0.5, 1.5]], 2.03, [0, 0, 0], { m: 'glass', bevel: 0.01 })
    k.box(C.teal, [2.04, 0.3, 5], [0, 1.1, -0.1], { r: 0.02 })
    for (let i = 0; i < 4; i += 1) k.box(C.dark, [2.05, 0.07, 1.4], [0, 1.6 + i * 0.18, -1.5], { r: 0 })
    for (const x of [-0.75, 0.75]) k.box(C.lamp, [0.36, 0.22, 0.08], [x, 0.95, 2.76], { r: 0.02, m: 'glow' })
    k.wheels(1.8, [1.7, -1.7], 0.42)
  },
  car(k) {
    k.profile(C.roof, [[-2.1, 0.35], [2.1, 0.35], [2.15, 0.8], [1.2, 0.95], [0.5, 1.45], [-1.1, 1.45], [-1.7, 0.95], [-2.15, 0.85]], 1.75, [0, 0, 0], { bevel: 0.09 })
    k.profile(C.glass, [[1.02, 0.97], [0.45, 1.38], [-1.02, 1.38], [-1.5, 0.97]], 1.78, [0, 0, 0], { m: 'glass', bevel: 0.01 })
    for (const x of [-0.6, 0.6]) k.box(C.lamp, [0.34, 0.14, 0.07], [x, 0.7, 2.2], { r: 0.02, m: 'glow' })
    k.wheels(1.55, [1.3, -1.3], 0.33, 0.22)
  },
  worker(k) {
    person(k, { shirt: C.orange, trousers: C.navy, vest: C.yellow, hat: C.yellow })
    k.tube(C.trunk, 0.02, 0.02, 1.3, [0.42, 0.75, 0.25], { n: 6 }).box(C.steel, [0.24, 0.3, 0.04], [0.42, 0.15, 0.25], { m: 'metal' })
  },
  officer(k) {
    person(k, { shirt: C.white, trousers: C.navy })
    k.box(C.blue, [0.28, 0.36, 0.05], [0.24, 1.12, 0.3], { rot: [-0.5, 0, 0] })
  },
  citizen(k) { person(k, { shirt: C.teal, trousers: C.dark }) },
  cow(k) {
    k.add('matte', new THREE.CapsuleGeometry(0.4, 1, 5, 14), C.cow, [0, 1.1, 0], [Math.PI / 2, 0, 0])
    k.ball(C.hide, 0.33, [0.17, 1.25, -0.3], { scale: [0.8, 0.8, 1.2] }).ball(C.cow, 0.26, [0, 1.52, 0.35], { scale: [0.8, 0.7, 1] })
    k.limb(C.cow, 0.2, 0.42, [0, 1.38, 0.85], [0.7, 0, 0])
    k.add('matte', new THREE.CapsuleGeometry(0.16, 0.26, 4, 10), C.hide, [0, 1.55, 1.2], [1.95, 0, 0])
    for (const x of [-1, 1]) {
      k.ball(C.hide, 0.12, [x * 0.24, 1.66, 1.02], { scale: [1.3, 0.5, 0.6], detail: 1 })
      k.add('matte', new THREE.ConeGeometry(0.04, 0.24, 7), C.dark, [x * 0.12, 1.84, 1.05], [0.2, 0, -x * 0.35])
      for (const z of [-0.6, 0.55]) k.limb(C.cow, 0.09, 0.62, [x * 0.24, 0.42, z]).tube(C.dark, 0.1, 0.11, 0.1, [x * 0.24, 0.05, z], { n: 8 })
    }
    k.limb(C.hide, 0.03, 0.7, [0, 0.95, -0.98], [0.15, 0, 0])
  },
  bins(k) {
    ;[C.green, C.blue].forEach((color, i) => {
      const x = -0.55 + i * 1.1
      k.add('matte', new THREE.CylinderGeometry(0.62, 0.5, 1.15, 4).rotateY(Math.PI / 4), color, [x, 0.75, 0])
      k.box(color, [0.98, 0.12, 1], [x, 1.38, 0.02], { rot: [0.08, 0, 0] })
      k.box(C.dark, [0.7, 0.07, 0.09], [x, 1.32, -0.52], { r: 0.02 })
      for (const s of [-0.3, 0.3]) k.tube(C.tyre, 0.13, 0.13, 0.09, [x + s, 0.13, -0.34], { rot: [0, 0, Math.PI / 2], n: 12 })
    })
    for (const [x, z, s, c] of [[1.4, 0.3, 0.34, C.dark], [1.75, -0.1, 0.28, C.navy], [1.3, -0.35, 0.25, C.dark]]) {
      k.ball(c, s, [x, s * 0.8, z], { scale: [1, 0.85, 1] }).tube(c, 0.05, 0.1, 0.12, [x, s * 1.7, z], { n: 7 })
    }
  },
  barricade(k) {
    for (const x of [-0.95, 0.95]) for (const s of [-1, 1]) k.box(C.steel, [0.08, 1.15, 0.08], [x, 0.55, s * 0.2], { r: 0.02, m: 'metal', rot: [s * -0.3, 0, 0] })
    for (const y of [0.62, 0.98]) for (let i = 0; i < 6; i += 1) k.box(i % 2 ? C.white : C.orange, [0.37, 0.22, 0.06], [-0.93 + i * 0.37, y, 0.17 - (y - 0.6) * 0.25], { r: 0 })
    k.ball(C.orange, 0.09, [-0.95, 1.2, 0], { m: 'glow', detail: 1 }).ball(C.orange, 0.09, [0.95, 1.2, 0], { m: 'glow', detail: 1 })
  },
  cone(k) {
    k.box(C.orange, [0.5, 0.06, 0.5], [0, 0.03, 0], { r: 0.02 }).tube(C.orange, 0.04, 0.18, 0.72, [0, 0.42, 0]).tube(C.white, 0.09, 0.125, 0.16, [0, 0.46, 0])
  },
  pipe_works(k) {
    k.box(C.soil, [3.4, 0.14, 7.4], [0, 0.06, 0], { r: 0.05 }).box(0x7d6350, [1.9, 0.1, 6.6], [0, 0.13, 0], { r: 0.03 })
    k.tube(C.blue, 0.42, 0.42, 6.4, [0, 0.55, 0], { rot: [Math.PI / 2, 0, 0], m: 'metal', n: 20 })
    for (const z of [-2.1, 0, 2.1]) k.tube(C.navy, 0.55, 0.55, 0.24, [0, 0.55, z], { rot: [Math.PI / 2, 0, 0], m: 'metal', n: 20 })
    k.tube(C.navy, 0.16, 0.2, 0.7, [0, 1.15, 0], { m: 'metal' })
    k.add('metal', new THREE.TorusGeometry(0.36, 0.05, 8, 22), C.red, [0, 1.52, 0], [Math.PI / 2, 0, 0])
    for (const a of [0, 1.05, 2.1]) k.box(C.red, [0.7, 0.04, 0.05], [0, 1.52, 0], { r: 0, rot: [0, a, 0] })
    for (const [x, z, r] of [[1.9, -2, 0.7], [2.1, -0.8, 0.55], [1.9, 2.2, 0.6]]) k.ball(C.soil, r, [x, 0.15, z], { scale: [1, 0.55, 1.2], detail: 1 })
    k.add('glass', new THREE.CircleGeometry(1.1, 22), C.water, [-1.7, 0.09, 1.2], [-Math.PI / 2, 0, 0])
  },
  pothole(k) {
    k.add('matte', new THREE.CircleGeometry(1.5, 11), 0x59646d, [0, 0.06, 0], [-Math.PI / 2, 0, 0], [1, 1.25, 1])
    k.add('matte', new THREE.CircleGeometry(1.15, 9), 0x3d464d, [0.05, 0.07, 0], [-Math.PI / 2, 0, 0.3], [1, 1.25, 1])
    for (let i = 0; i < 12; i += 1) { const a = i * 0.55; k.ball(0x7b868e, 0.12 + (i % 3) * 0.05, [Math.cos(a) * 1.5, 0.1, Math.sin(a) * 1.8], { detail: 0 }) }
    k.box(0x46505a, [3.2, 0.05, 2.6], [0, 0.04, 3.6], { r: 0.02 })
  },
  drain(k) {
    k.box(C.concrete, [2.6, 0.18, 2.6], [0, 0.09, 0], { r: 0.04 })
    k.tube(C.dark, 0.78, 0.78, 0.06, [0, 0.2, 0], { n: 24 })
    k.tube(C.steel, 0.7, 0.7, 0.1, [1.3, 0.26, 0.9], { m: 'metal', n: 24, rot: [0, 0, -0.16] })
    for (let i = -2; i <= 2; i += 1) k.box(C.dark, [0.08, 0.05, 1.1], [1.3 + i * 0.2, 0.33 - i * 0.032, 0.9], { r: 0 })
    k.box(C.concrete, [0.9, 0.3, 6], [-2.2, 0.15, 0], { r: 0.04 })
    for (let i = 0; i < 12; i += 1) k.box(C.dark, [0.62, 0.04, 0.16], [-2.2, 0.31, -2.6 + i * 0.47], { r: 0 })
    k.add('glass', new THREE.CircleGeometry(1.6, 20), 0x7fa7b5, [0.2, 0.21, -1.2], [-Math.PI / 2, 0, 0], [1.2, 0.7, 1])
  },
}

function person(k, { shirt, trousers, vest, hat }) {
  for (const x of [-0.11, 0.11]) k.limb(trousers, 0.09, 0.62, [x, 0.48, 0]).box(C.dark, [0.15, 0.1, 0.28], [x, 0.05, 0.05])
  k.add('matte', new THREE.CapsuleGeometry(0.2, 0.36, 4, 12), shirt, [0, 1.12, 0], undefined, [1, 1, 0.72])
  if (vest) {
    k.add('matte', new THREE.CapsuleGeometry(0.215, 0.24, 4, 12), vest, [0, 1.12, 0], undefined, [1, 1, 0.74])
    k.tube(C.white, 0.222, 0.222, 0.05, [0, 1.08, 0], { n: 14 })
  }
  for (const x of [-1, 1]) k.limb(shirt, 0.065, 0.36, [x * 0.29, 1.14, 0.06], [-0.35, 0, x * 0.16]).ball(C.skin, 0.07, [x * 0.33, 0.88, 0.18], { detail: 1 })
  k.tube(C.skin, 0.06, 0.07, 0.12, [0, 1.46, 0], { n: 8 }).ball(C.skin, 0.145, [0, 1.62, 0], { scale: [0.92, 1.08, 0.95] })
  if (hat) {
    k.add('matte', new THREE.SphereGeometry(0.175, 14, 7, 0, Math.PI * 2, 0, Math.PI / 2), hat, [0, 1.66, 0])
    k.tube(hat, 0.22, 0.22, 0.025, [0, 1.665, 0.03], { n: 16 })
  } else {
    k.add('matte', new THREE.SphereGeometry(0.16, 12, 6, 0, Math.PI * 2, 0, Math.PI / 2), C.dark, [0, 1.65, -0.015])
  }
}

let total = 0
for (const [name, build] of Object.entries(models)) {
  const kit = new Kit()
  build(kit)
  const scene = kit.scene()
  scene.name = name
  const glb = Buffer.from(await new GLTFExporter().parseAsync(scene, { binary: true }))
  writeFileSync(new URL(`${name}.glb`, OUT), glb)
  total += glb.length
  const triangles = scene.children.reduce((sum, m) => sum + m.geometry.index.count / 3, 0)
  console.log(name.padEnd(16), `${(glb.length / 1024).toFixed(0)} KB`, `${triangles} triangles`)
}
console.log('total', `${(total / 1024).toFixed(0)} KB`)
