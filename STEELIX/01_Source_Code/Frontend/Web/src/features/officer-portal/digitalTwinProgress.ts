import * as THREE from 'three'

const DONE = 0x14896a

class Ring extends THREE.Curve<THREE.Vector3> {
  constructor() { super() }

  // Starts at the front of the platform and runs clockwise.
  getPoint(t: number, target = new THREE.Vector3()) {
    const angle = t * Math.PI * 2
    return target.set(-Math.sin(angle) * 1.235, 0, Math.cos(angle) * 1.235)
  }
}

/** A tube that can be drawn part of the way along its curve. */
function growingTube(curve: THREE.Curve<THREE.Vector3>, segments: number, radius: number) {
  const material = new THREE.MeshBasicMaterial({ color: DONE })
  const mesh = new THREE.Mesh(new THREE.TubeGeometry(curve, segments, radius, 8, false), material)
  const draw = (share: number) => {
    mesh.visible = share > 0
    mesh.geometry.setDrawRange(0, Math.round(segments * share) * 8 * 6)
  }
  draw(0)
  return { mesh, material, draw }
}

export const createRouteFill = (curve: THREE.Curve<THREE.Vector3>) => growingTube(curve, 32, 0.062)

/** The ring, floor tint and check badge that show how far one stage has come. */
export function addStageProgress(group: THREE.Group) {
  const ring = growingTube(new Ring(), 72, 0.068)
  ring.mesh.position.y = 0.11
  const tint = new THREE.MeshBasicMaterial({ color: DONE, transparent: true, opacity: 0, depthWrite: false })
  const floor = new THREE.Mesh(new THREE.CircleGeometry(1.17, 48), tint)
  floor.rotation.x = -Math.PI / 2
  floor.position.y = 0.18

  const badge = new THREE.Group()
  const face = new THREE.Mesh(new THREE.CylinderGeometry(0.3, 0.3, 0.09, 36), new THREE.MeshStandardMaterial({ color: DONE, roughness: 0.4 }))
  face.rotation.x = Math.PI / 2
  face.castShadow = true
  badge.add(face)
  const white = new THREE.MeshBasicMaterial({ color: 0xffffff })
  for (const [x, y, length, angle] of [[-0.085, -0.035, 0.17, -0.8], [0.05, 0.015, 0.3, 0.85]]) {
    const stroke = new THREE.Mesh(new THREE.BoxGeometry(length, 0.062, 0.03), white)
    stroke.position.set(x, y, 0.06)
    stroke.rotation.z = angle
    badge.add(stroke)
  }
  badge.position.set(0.98, 0.5, 0.72)
  group.add(ring.mesh, floor, badge)

  ring.material.transparent = true

  /** `activeColor` marks a stage that is under way. Its short arc turns with `spin`; one that waits has a full ring that breathes with `glow`. */
  return (fill: number, pop: number, activeColor: number | null, spin: number, glow: number, eye: THREE.Vector3) => {
    const active = fill === 0 && activeColor !== null
    ring.draw(active ? (spin ? 0.3 : 1) : fill)
    ring.material.opacity = active ? glow : 1
    ring.material.color.setHex(active ? activeColor : DONE)
    ring.mesh.rotation.y = active ? -spin : 0
    tint.opacity = fill * 0.2
    badge.visible = fill === 1
    badge.scale.setScalar(1 + pop * 0.45)
    badge.lookAt(eye)
  }
}
