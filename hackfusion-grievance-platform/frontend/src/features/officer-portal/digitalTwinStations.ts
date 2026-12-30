import * as THREE from 'three'
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js'
import type { StationId } from './agenticEventMapper'

function finish(color: number) {
  return new THREE.MeshStandardMaterial({ color, roughness: 0.48, metalness: 0.12 })
}

export function createStationMaterials(dark: boolean) {
  return {
    porcelain: finish(dark ? 0x475b70 : 0xffffff),
    navy: finish(0x153453), steel: finish(0x7195ac), blue: finish(0x237fc2),
    teal: finish(0x008c99), mint: finish(0x68e1d3), amber: finish(0xffab26),
    red: finish(0xdb5351), skin: finish(0xc78557), paper: finish(0xe9f8ff),
  }
}

export function buildStationModel(id: StationId, pos: [number, number, number], mats: ReturnType<typeof createStationMaterials>) {
  const group = new THREE.Group()
  group.position.fromArray(pos)
  const hitTargets: THREE.Mesh[] = []
  const { porcelain, navy, steel, blue, teal, mint, amber, red, skin, paper } = mats
  const beaconMat = finish(0x94a3b8)
  const haloMat = new THREE.MeshBasicMaterial({ transparent: true })
  function part(geometry: THREE.BufferGeometry, material: THREE.Material, x: number, y: number, z: number) {
    const mesh = new THREE.Mesh(geometry, material)
    mesh.position.set(x, y, z)
    mesh.castShadow = mesh.receiveShadow = true
    mesh.userData.stationId = id
    group.add(mesh)
    hitTargets.push(mesh)
    return mesh
  }
  function box(material: THREE.Material, x: number, y: number, z: number, w: number, h: number, d: number, radius = 0.035) {
    return part(new RoundedBoxGeometry(w, h, d, 2, radius), material, x, y, z)
  }
  function disc(material: THREE.Material, x: number, y: number, z: number, radius: number, height: number) {
    return part(new THREE.CylinderGeometry(radius, radius, height, 40), material, x, y, z)
  }
  function sphere(material: THREE.Material, x: number, y: number, z: number, radius: number) {
    return part(new THREE.SphereGeometry(radius, 20, 14), material, x, y, z)
  }
  function bar(material: THREE.Material, x: number, y: number, z: number, length: number, angle: number, width = 0.055) {
    box(material, x, y, z, length, width, width).rotation.z = angle
  }
  function check(x: number, y: number, z: number, material: THREE.Material) {
    bar(material, x - 0.1, y - 0.05, z, 0.18, -0.8, 0.07)
    bar(material, x + 0.07, y, z, 0.34, 0.85, 0.07)
  }
  function person(x: number, z: number, shirt: THREE.Material, helmet = false) {
    for (const side of [-1, 1]) {
      box(navy, x + side * 0.115, 0.46, z, 0.185, 0.56, 0.21, 0.075)
      box(navy, x + side * 0.115, 0.22, z + 0.05, 0.2, 0.14, 0.33)
      const sleeve = part(new THREE.CapsuleGeometry(0.084, 0.25, 5, 10), shirt, x + side * 0.267, 0.91, z + 0.06)
      sleeve.rotation.x = -0.5
      sphere(skin, x + side * 0.267, 0.71, z + 0.17, 0.085)
    }
    box(shirt, x, 0.9, z, 0.44, 0.58, 0.31, 0.12)
    box(helmet ? paper : mint, x, 0.86, z + 0.155, 0.41, 0.065, 0.02)
    sphere(skin, x, 1.38, z, 0.235)
    const cap = helmet ? amber : navy
    part(new THREE.SphereGeometry(0.25, 20, 10, 0, Math.PI * 2, 0, 1.45), cap, x, 1.43, z)
    if (helmet) disc(amber, x, 1.46, z + 0.03, 0.29, 0.055)
    for (const side of [-1, 1]) sphere(navy, x + side * 0.085, 1.36, z + 0.219, 0.021)
  }
  function photo(x: number, y: number, z: number) {
    box(paper, x, y, z, 0.86, 0.68, 0.075)
    box(blue, x, y + 0.04, z + 0.04, 0.75, 0.5, 0.025)
    sphere(amber, x + 0.19, y + 0.15, z + 0.065, 0.082)
    part(new THREE.ConeGeometry(0.25, 0.34, 4), mint, x - 0.1, y - 0.04, z + 0.08)
  }
  function envelope(x: number, y: number, z: number) {
    box(paper, x, y, z, 0.82, 0.54, 0.11)
    for (const side of [-1, 1]) bar(teal, x + side * 0.185, y + 0.07, z + 0.06, 0.47, side * 0.62)
  }

  disc(navy, 0, 0, 0, 1.22, 0.16)
  disc(porcelain, 0, 0.115, 0, 1.19, 0.11)
  const haloMesh = part(new THREE.TorusGeometry(1.235, 0.045, 10, 64), haloMat, 0, 0.085, 0)
  haloMesh.rotation.x = Math.PI / 2
  disc(beaconMat, 0, 0.175, 0.99, 0.1, 0.04)

  if (id === 'ai_understanding' || id === 'officer_approval') {
    const review = id === 'officer_approval'
    box(navy, 0, 0.56, 0, 1.86, 0.13, 0.87)
    for (const side of [-1, 1]) box(steel, side * 0.72, 0.35, 0, 0.12, 0.4, 0.7)
    box(steel, 0, 0.82, -0.16, 0.25, 0.45, 0.13)
    box(navy, 0, 1.34, -0.16, 1.76, 1.12, 0.17, 0.09)
    box(review ? teal : blue, 0, 1.34, -0.066, 1.59, 0.94, 0.03)
    box(paper, 0, 0.65, 0.26, 0.87, 0.055, 0.25)
    if (review) {
      photo(-0.28, 1.34, 0)
      check(0.47, 1.37, 0.03, paper)
      disc(amber, 0.63, 0.7, 0.23, 0.15, 0.1)
      sphere(navy, 0.63, 0.85, 0.23, 0.12)
    } else {
      for (let i = 0; i < 6; i++) {
        const angle = i * Math.PI / 3
        const x = 0.32 * Math.cos(angle)
        const y = 0.32 * Math.sin(angle)
        bar(paper, x / 2 - 0.31, 1.34 + y / 2, 0, 0.32, angle, 0.025)
        sphere(mint, x - 0.31, 1.34 + y, 0, 0.065)
      }
      sphere(amber, -0.31, 1.34, 0, 0.105)
      for (let i = 0; i < 4; i++) box(paper, 0.4, 1.63 - i * 0.18, 0, 0.52 - i * 0.07, 0.065, 0.04)
    }
  } else if (id === 'contractor_discovery') {
    person(-0.45, -0.25, teal, true)
    person(0.45, -0.25, blue, true)
    box(navy, 0, 0.48, 0.38, 1.68, 0.62, 0.47)
    box(porcelain, 0, 0.81, 0.38, 1.83, 0.1, 0.58)
    part(new THREE.TorusGeometry(0.19, 0.043, 10, 28), mint, -0.06, 0.51, 0.64)
    bar(mint, 0.14, 0.33, 0.64, 0.25, -0.76, 0.075)
  } else if (id === 'contractor_comms') {
    disc(steel, 0, 0.26, 0, 0.58, 0.18)
    for (const side of [-1, 1]) bar(navy, side * 0.2, 0.97, 0, 1.52, Math.PI / 2 + side * 0.24, 0.1)
    sphere(amber, 0, 1.77, 0, 0.15)
    for (const radius of [0.39, 0.65]) {
      for (const angle of [-0.72, Math.PI - 0.72]) {
        part(new THREE.TorusGeometry(radius, 0.054, 8, 24, 1.44), teal, 0, 1.77, 0).rotation.z = angle
      }
    }
    envelope(0, 0.86, 0.32)
  } else if (id === 'field_ops') {
    person(-0.65, 0.24, amber, true)
    box(porcelain, 0.32, 0.77, -0.17, 1.32, 0.88, 0.85, 0.12)
    box(blue, 0.32, 0.92, -0.17, 1.35, 0.3, 0.87)
    box(amber, 0.32, 0.58, -0.17, 1.36, 0.13, 0.88)
    box(amber, 0.65, 1.27, -0.17, 0.32, 0.13, 0.42)
    for (const x of [-0.09, 0.73]) {
      for (const z of [-0.59, 0.26]) {
        disc(navy, x, 0.38, z, 0.22, 0.13).rotation.x = Math.PI / 2
        disc(steel, x, 0.38, z, 0.1, 0.15).rotation.x = Math.PI / 2
      }
    }
    part(new THREE.ConeGeometry(0.18, 0.48, 20), amber, 0.29, 0.41, 0.63)
    disc(paper, 0.29, 0.4, 0.63, 0.105, 0.07)
    bar(steel, -0.45, 0.8, 0.49, 0.59, 1.12, 0.085)
    part(new THREE.TorusGeometry(0.108, 0.045, 8, 20, 4.7), steel, -0.3, 1.1, 0.49).rotation.z = 1.9
  } else if (id === 'evidence_verification') {
    person(-0.53, 0, teal, true)
    photo(0.39, 0.81, 0.15)
    bar(blue, 0.39, 1.49, 0.15, 0.51, Math.PI / 2, 0.11)
    for (const side of [-1, 1]) bar(blue, 0.39 + side * 0.11, 1.74, 0.15, 0.36, -side * 0.78, 0.12)
  } else {
    const response = id === 'acceptance'
    const resolved = id === 'citizen_notification'
    person(-0.51, 0, response ? amber : resolved ? teal : blue, response)
    box(navy, 0.44, 1, 0.14, 0.83, 1.49, 0.18, 0.09)
    box(paper, 0.44, 1.02, 0.24, 0.7, 1.22, 0.035)
    box(steel, 0.44, 1.55, 0.28, 0.21, 0.045, 0.02)
    if (response) {
      check(0.44, 1.26, 0.28, teal)
      for (const angle of [-0.79, 0.79]) bar(red, 0.44, 0.79, 0.28, 0.38, angle, 0.08)
    } else if (resolved) {
      part(new THREE.TorusGeometry(0.27, 0.036, 8, 36), teal, 0.44, 1.09, 0.3)
      check(0.44, 1.09, 0.3, teal)
    } else {
      box(blue, 0.44, 1.14, 0.29, 0.59, 0.44, 0.05)
      for (const x of [0.28, 0.44, 0.6]) sphere(paper, x, 1.14, 0.34, 0.044)
    }
    box(beaconMat, 0.44, 0.51, 0.29, 0.38, 0.065, 0.035)
  }
  return { group, hitTargets, haloMesh, haloMat, beaconMat }
}

export type StationBuildResult = ReturnType<typeof buildStationModel>
