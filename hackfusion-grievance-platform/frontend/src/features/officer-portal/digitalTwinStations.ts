import * as THREE from 'three'
import type { StationId } from './agenticEventMapper'

export type FieldCategory = 'water' | 'roads' | 'lighting' | 'sanitation' | 'environment'

export function inferFieldCategory(title?: string | null, dept?: string | null): FieldCategory {
  const txt = `${title ?? ''} ${dept ?? ''}`.toLowerCase()
  if (txt.includes('water') || txt.includes('pipe') || txt.includes('leak') || txt.includes('supply')) {
    return 'water'
  }
  if (txt.includes('road') || txt.includes('pothole') || txt.includes('asphalt') || txt.includes('street') && !txt.includes('light')) {
    return 'roads'
  }
  if (txt.includes('light') || txt.includes('electric') || txt.includes('pole') || txt.includes('wire') || txt.includes('power')) {
    return 'lighting'
  }
  if (txt.includes('drain') || txt.includes('sewer') || txt.includes('garbage') || txt.includes('waste') || txt.includes('sanit')) {
    return 'sanitation'
  }
  return 'environment'
}

export interface SharedCityMaterials {
  wall: THREE.MeshStandardMaterial
  wallAlt: THREE.MeshStandardMaterial
  glass: THREE.MeshStandardMaterial
  darkMetal: THREE.MeshStandardMaterial
  brandTeal: THREE.MeshStandardMaterial
  cyanAccent: THREE.MeshStandardMaterial
  emerald: THREE.MeshStandardMaterial
  amber: THREE.MeshStandardMaterial
  danger: THREE.MeshStandardMaterial
  road: THREE.MeshStandardMaterial
  sidewalk: THREE.MeshStandardMaterial
  waterBlue: THREE.MeshStandardMaterial
  skin: THREE.MeshStandardMaterial
  hatYellow: THREE.MeshStandardMaterial
}

export function createCityMaterials(isDark: boolean): SharedCityMaterials {
  return {
    wall: new THREE.MeshStandardMaterial({ color: isDark ? 0x2f3a47 : 0xf8fbff, roughness: 0.58, metalness: 0.04 }),
    wallAlt: new THREE.MeshStandardMaterial({ color: isDark ? 0x26303b : 0xe4f0fb, roughness: 0.65, metalness: 0.05 }),
    glass: new THREE.MeshStandardMaterial({
      color: isDark ? 0x5288a1 : 0x73b3d4,
      roughness: 0.14,
      metalness: 0.42,
      transparent: true,
      opacity: 0.78,
    }),
    darkMetal: new THREE.MeshStandardMaterial({ color: isDark ? 0x5b6b7c : 0x2e4a66, roughness: 0.45, metalness: 0.55 }),
    brandTeal: new THREE.MeshStandardMaterial({ color: isDark ? 0x8ac7d7 : 0x1d5b79, roughness: 0.4, metalness: 0.2 }),
    cyanAccent: new THREE.MeshStandardMaterial({ color: 0x06b6d4, emissive: 0x06b6d4, emissiveIntensity: 0.35, roughness: 0.25 }),
    emerald: new THREE.MeshStandardMaterial({ color: 0x206444, emissive: 0x10b981, emissiveIntensity: 0.22, roughness: 0.35 }),
    amber: new THREE.MeshStandardMaterial({ color: 0xd9822b, emissive: 0xf59e0b, emissiveIntensity: 0.25, roughness: 0.35 }),
    danger: new THREE.MeshStandardMaterial({ color: 0xdc2626, emissive: 0xef4444, emissiveIntensity: 0.32, roughness: 0.35 }),
    road: new THREE.MeshStandardMaterial({ color: isDark ? 0x1b2026 : 0x3b5166, roughness: 0.85, metalness: 0.06 }),
    sidewalk: new THREE.MeshStandardMaterial({ color: isDark ? 0x303944 : 0xf1f7fd, roughness: 0.9, metalness: 0.02 }),
    waterBlue: new THREE.MeshStandardMaterial({ color: 0x2a8bb8, roughness: 0.15, metalness: 0.3, transparent: true, opacity: 0.9 }),
    skin: new THREE.MeshStandardMaterial({ color: 0xe6b99a, roughness: 0.8 }),
    hatYellow: new THREE.MeshStandardMaterial({ color: 0xf59e0b, roughness: 0.45, metalness: 0.1 }),
  }
}

export function buildPersonFigure(
  shirtMat: THREE.Material,
  skinMat: THREE.Material,
  hatMat?: THREE.Material,
): THREE.Group {
  const person = new THREE.Group()
  const legs = new THREE.Mesh(new THREE.CylinderGeometry(0.11, 0.1, 0.36, 8), shirtMat)
  legs.position.y = 0.18
  legs.castShadow = true
  person.add(legs)

  const torso = new THREE.Mesh(new THREE.CylinderGeometry(0.14, 0.12, 0.42, 10), shirtMat)
  torso.position.y = 0.56
  torso.castShadow = true
  person.add(torso)

  const head = new THREE.Mesh(new THREE.SphereGeometry(0.14, 12, 12), skinMat)
  head.position.y = 0.92
  head.castShadow = true
  person.add(head)

  if (hatMat) {
    const hat = new THREE.Mesh(new THREE.SphereGeometry(0.155, 12, 8, 0, Math.PI * 2, 0, Math.PI / 2), hatMat)
    hat.position.y = 0.97
    person.add(hat)
    const brim = new THREE.Mesh(new THREE.CylinderGeometry(0.19, 0.19, 0.03, 12), hatMat)
    brim.position.y = 0.96
    person.add(brim)
  }
  return person
}

export function buildUtilityVan(accentMat: THREE.Material, bodyMat: THREE.Material, wheelMat: THREE.Material): THREE.Group {
  const van = new THREE.Group()
  const body = new THREE.Mesh(new THREE.BoxGeometry(0.95, 0.44, 0.52), bodyMat)
  body.position.y = 0.32
  body.castShadow = true
  van.add(body)

  const stripe = new THREE.Mesh(new THREE.BoxGeometry(0.97, 0.1, 0.54), accentMat)
  stripe.position.y = 0.28
  van.add(stripe)

  const roofBar = new THREE.Mesh(new THREE.BoxGeometry(0.28, 0.07, 0.36), accentMat)
  roofBar.position.set(0.1, 0.57, 0)
  van.add(roofBar)

  for (const [wx, wz] of [
    [-0.28, 0.26],
    [0.28, 0.26],
    [-0.28, -0.26],
    [0.28, -0.26],
  ]) {
    const wheel = new THREE.Mesh(new THREE.CylinderGeometry(0.12, 0.12, 0.08, 12), wheelMat)
    wheel.rotation.x = Math.PI / 2
    wheel.position.set(wx, 0.12, wz)
    van.add(wheel)
  }
  return van
}

export function buildSmartCityBackdrop(isDark: boolean, mats: SharedCityMaterials): THREE.Group {
  const group = new THREE.Group()

  // Main tiered architectural slab
  const slabTop = new THREE.Mesh(
    new THREE.BoxGeometry(19.5, 0.48, 11.4),
    new THREE.MeshStandardMaterial({ color: isDark ? 0x20252c : 0xdcebf7, roughness: 0.9, metalness: 0.04 }),
  )
  slabTop.position.y = -0.24
  slabTop.receiveShadow = true
  group.add(slabTop)

  const slabBase = new THREE.Mesh(
    new THREE.BoxGeometry(18.9, 0.42, 10.8),
    new THREE.MeshStandardMaterial({ color: isDark ? 0x171b21 : 0xbcd4e8, roughness: 0.92, metalness: 0.05 }),
  )
  slabBase.position.y = -0.69
  group.add(slabBase)

  // Clean horizontal & vertical road loop connecting operational zones
  const roadMainH = new THREE.Mesh(new THREE.BoxGeometry(18.2, 0.04, 1.15), mats.road)
  roadMainH.position.set(0, 0.02, 0.1)
  roadMainH.receiveShadow = true
  group.add(roadMainH)

  const sidewalkH = new THREE.Mesh(new THREE.BoxGeometry(18.4, 0.06, 1.5), mats.sidewalk)
  sidewalkH.position.set(0, 0.008, 0.1)
  sidewalkH.receiveShadow = true
  group.add(sidewalkH)

  for (let x = -8; x <= 8; x += 1.6) {
    const dash = new THREE.Mesh(
      new THREE.BoxGeometry(0.65, 0.01, 0.07),
      new THREE.MeshBasicMaterial({ color: isDark ? 0x8ac7d7 : 0xf0f8ff, transparent: true, opacity: 0.65 }),
    )
    dash.position.set(x, 0.048, 0.1)
    group.add(dash)
  }

  // Subtle background residential skyline blocks on far north edge
  const bgPositions: Array<[number, number, number, number, number]> = [
    [-8.2, -4.6, 1.0, 1.7, 0.95],
    [-6.6, -4.7, 0.9, 1.25, 0.85],
    [6.9, -4.5, 1.1, 1.9, 0.95],
    [8.3, -4.3, 0.95, 1.4, 0.9],
    [7.8, 4.3, 1.0, 1.35, 0.9],
    [-8.2, 4.1, 1.05, 1.5, 0.9],
  ]
  for (const [bx, bz, bw, bh, bd] of bgPositions) {
    const b = new THREE.Mesh(new THREE.BoxGeometry(bw, bh, bd), mats.wallAlt)
    b.position.set(bx, bh / 2, bz)
    b.castShadow = true
    b.receiveShadow = true
    group.add(b)
    const band = new THREE.Mesh(new THREE.BoxGeometry(bw + 0.03, 0.16, bd + 0.03), mats.glass)
    band.position.set(bx, bh * 0.62, bz)
    group.add(band)
  }

  // Instanced low-poly civic trees (single draw call!)
  const treeCoords: Array<[number, number]> = [
    [-8.5, -1.6], [-8.4, 1.9], [-5.4, -4.6], [-2.1, -4.8],
    [1.8, -4.8], [5.2, -4.5], [8.5, -1.4], [8.4, 1.8],
    [5.6, 4.5], [0.4, 4.7], [-3.2, 4.7], [-6.1, 4.4],
  ]
  const trunkGeo = new THREE.CylinderGeometry(0.05, 0.08, 0.44, 6)
  const canopyGeo = new THREE.IcosahedronGeometry(0.32, 0)
  const trunkInst = new THREE.InstancedMesh(
    trunkGeo,
    new THREE.MeshStandardMaterial({ color: 0x7c624e, roughness: 0.95 }),
    treeCoords.length,
  )
  const canopyInst = new THREE.InstancedMesh(
    canopyGeo,
    new THREE.MeshStandardMaterial({ color: isDark ? 0x2f634f : 0x4b916f, roughness: 0.9 }),
    treeCoords.length,
  )
  const dummy = new THREE.Object3D()
  treeCoords.forEach(([tx, tz], idx) => {
    dummy.position.set(tx, 0.22, tz)
    dummy.scale.setScalar(1)
    dummy.updateMatrix()
    trunkInst.setMatrixAt(idx, dummy.matrix)

    dummy.position.set(tx, 0.64, tz)
    dummy.scale.setScalar(0.88 + (idx % 3) * 0.14)
    dummy.updateMatrix()
    canopyInst.setMatrixAt(idx, dummy.matrix)
  })
  trunkInst.castShadow = true
  canopyInst.castShadow = true
  group.add(trunkInst, canopyInst)

  return group
}

export interface StationBuildResult {
  group: THREE.Group
  beaconMat: THREE.MeshStandardMaterial
  haloMat: THREE.MeshBasicMaterial
  haloMesh: THREE.Mesh
  animParts: {
    spinner?: THREE.Object3D
    floater?: THREE.Object3D
    scanBar?: THREE.Object3D
    fieldGroups?: Record<FieldCategory, THREE.Group>
    contractorMarkers?: THREE.Mesh[]
    channelRings?: {
      whatsapp: THREE.Mesh
      email: THREE.Mesh
      phone: THREE.Mesh
    }
    shield?: THREE.Mesh
  }
  hitTargets: THREE.Object3D[]
}

function tagHits(root: THREE.Object3D, id: StationId): THREE.Object3D[] {
  const arr: THREE.Object3D[] = []
  root.traverse((obj) => {
    if (obj instanceof THREE.Mesh) {
      obj.userData.stationId = id
      arr.push(obj)
    }
  })
  return arr
}

export function buildStationModel(
  id: StationId,
  pos: [number, number, number],
  mats: SharedCityMaterials,
): StationBuildResult {
  const group = new THREE.Group()
  group.position.set(pos[0], 0, pos[2])

  // Architectural circular base pad
  const pad = new THREE.Mesh(new THREE.CylinderGeometry(1.18, 1.28, 0.16, 24), mats.sidewalk)
  pad.position.y = 0.08
  pad.receiveShadow = true
  pad.castShadow = true
  group.add(pad)

  const haloMat = new THREE.MeshBasicMaterial({ color: 0x1d5b79, transparent: true, opacity: 0.2 })
  const haloMesh = new THREE.Mesh(new THREE.TorusGeometry(1.3, 0.045, 8, 36), haloMat)
  haloMesh.rotation.x = Math.PI / 2
  haloMesh.position.y = 0.05
  group.add(haloMesh)

  const beaconMat = new THREE.MeshStandardMaterial({
    color: 0x94a3b8,
    emissive: 0x94a3b8,
    emissiveIntensity: 0.3,
    roughness: 0.25,
  })

  const animParts: StationBuildResult['animParts'] = {}

  if (id === 'intake') {
    // Citizen + floating complaint document + intake kiosk
    const kiosk = new THREE.Mesh(new THREE.BoxGeometry(0.65, 1.05, 0.5), mats.wall)
    kiosk.position.set(0.32, 0.68, -0.1)
    kiosk.castShadow = true
    group.add(kiosk)

    const screen = new THREE.Mesh(new THREE.BoxGeometry(0.5, 0.42, 0.06), mats.glass)
    screen.position.set(0.32, 0.85, 0.16)
    group.add(screen)

    const citizen = buildPersonFigure(mats.brandTeal, mats.skin)
    citizen.position.set(-0.48, 0.16, 0.15)
    group.add(citizen)

    const doc = new THREE.Mesh(new THREE.BoxGeometry(0.32, 0.42, 0.04), mats.wall)
    doc.position.set(-0.08, 1.05, 0.15)
    doc.rotation.z = -0.2
    doc.castShadow = true
    group.add(doc)
    const docBadge = new THREE.Mesh(new THREE.SphereGeometry(0.08, 10, 10), beaconMat)
    docBadge.position.set(0.32, 1.48, -0.1)
    group.add(docBadge)
    animParts.floater = doc
  } else if (id === 'ai_understanding') {
    // AI glass scanner dome + rotating neural-network cluster + scan bar
    const base = new THREE.Mesh(new THREE.CylinderGeometry(0.76, 0.86, 0.42, 18), mats.wallAlt)
    base.position.y = 0.36
    base.castShadow = true
    group.add(base)

    const dome = new THREE.Mesh(
      new THREE.CylinderGeometry(0.62, 0.68, 1.15, 20),
      mats.glass,
    )
    dome.position.y = 1.12
    group.add(dome)

    const scanBar = new THREE.Mesh(new THREE.TorusGeometry(0.68, 0.04, 8, 28), beaconMat)
    scanBar.rotation.x = Math.PI / 2
    scanBar.position.y = 1.05
    group.add(scanBar)
    animParts.scanBar = scanBar

    const neural = new THREE.Group()
    neural.position.y = 1.15
    const core = new THREE.Mesh(new THREE.OctahedronGeometry(0.24, 0), mats.cyanAccent)
    neural.add(core)
    for (let i = 0; i < 6; i++) {
      const a = (i / 6) * Math.PI * 2
      const orb = new THREE.Mesh(new THREE.SphereGeometry(0.08, 10, 10), beaconMat)
      orb.position.set(Math.cos(a) * 0.42, Math.sin(i) * 0.14, Math.sin(a) * 0.42)
      neural.add(orb)
    }
    group.add(neural)
    animParts.spinner = neural
  } else if (id === 'department_routing') {
    // Three distinct municipal department buildings
    const waterB = new THREE.Mesh(new THREE.BoxGeometry(0.54, 1.35, 0.54), mats.waterBlue)
    waterB.position.set(-0.55, 0.83, -0.15)
    waterB.castShadow = true
    group.add(waterB)

    const civicHall = new THREE.Mesh(new THREE.BoxGeometry(0.68, 1.05, 0.62), mats.wall)
    civicHall.position.set(0.08, 0.68, -0.25)
    civicHall.castShadow = true
    group.add(civicHall)
    const domeTop = new THREE.Mesh(new THREE.SphereGeometry(0.28, 16, 10, 0, Math.PI * 2, 0, Math.PI / 2), mats.brandTeal)
    domeTop.position.set(0.08, 1.21, -0.25)
    group.add(domeTop)

    const sanitB = new THREE.Mesh(new THREE.BoxGeometry(0.5, 0.9, 0.5), mats.emerald)
    sanitB.position.set(0.62, 0.61, 0.12)
    sanitB.castShadow = true
    group.add(sanitB)

    const node = new THREE.Mesh(new THREE.OctahedronGeometry(0.18, 0), beaconMat)
    node.position.set(0.08, 1.72, -0.25)
    group.add(node)
    animParts.floater = node
  } else if (id === 'contractor_discovery') {
    // Geo map table + 3 contractor pins + miniature van
    const mapSlab = new THREE.Mesh(new THREE.BoxGeometry(1.75, 0.18, 1.35), mats.wallAlt)
    mapSlab.position.y = 0.25
    mapSlab.castShadow = true
    mapSlab.receiveShadow = true
    group.add(mapSlab)

    const pins: THREE.Mesh[] = []
    const pinCoords: Array<[number, number]> = [
      [-0.5, -0.32],
      [0.45, -0.25],
      [-0.1, 0.35],
    ]
    pinCoords.forEach(([px, pz], idx) => {
      const m = new THREE.Mesh(
        new THREE.ConeGeometry(0.15, 0.42, 12),
        idx === 0 ? beaconMat : mats.brandTeal.clone(),
      )
      m.rotation.x = Math.PI
      m.position.set(px, 0.62, pz)
      m.castShadow = true
      group.add(m)
      pins.push(m)
    })
    animParts.contractorMarkers = pins

    const van = buildUtilityVan(mats.brandTeal, mats.wall, mats.darkMetal)
    van.scale.setScalar(0.62)
    van.position.set(0.42, 0.34, 0.38)
    group.add(van)
  } else if (id === 'contractor_comms') {
    // Tilted 3D smartphone + 3 distinct channel rings (WhatsApp, Email, Phone)
    const phone = new THREE.Mesh(new THREE.BoxGeometry(0.86, 1.48, 0.1), mats.darkMetal)
    phone.position.set(0, 0.92, -0.1)
    phone.rotation.x = -0.14
    phone.castShadow = true
    group.add(phone)

    const screen = new THREE.Mesh(new THREE.BoxGeometry(0.74, 1.24, 0.04), mats.glass)
    screen.position.set(0, 0.92, -0.04)
    screen.rotation.x = -0.14
    group.add(screen)

    const waRing = new THREE.Mesh(new THREE.SphereGeometry(0.18, 12, 12), mats.emerald)
    waRing.position.set(-0.74, 1.15, 0.25)
    group.add(waRing)

    const emailRing = new THREE.Mesh(new THREE.BoxGeometry(0.36, 0.24, 0.08), mats.brandTeal)
    emailRing.position.set(0.76, 1.22, 0.22)
    group.add(emailRing)

    const phoneRing = new THREE.Mesh(new THREE.TorusGeometry(0.16, 0.055, 8, 16), mats.amber)
    phoneRing.position.set(0.74, 0.65, 0.35)
    group.add(phoneRing)

    const statusOrb = new THREE.Mesh(new THREE.OctahedronGeometry(0.18, 0), beaconMat)
    statusOrb.position.set(0, 1.92, -0.1)
    group.add(statusOrb)
    animParts.floater = statusOrb
    animParts.channelRings = { whatsapp: waRing, email: emailRing, phone: phoneRing }
  } else if (id === 'field_ops') {
    // Category-specific fieldwork scenes + worker & van
    const worker = buildPersonFigure(mats.brandTeal, mats.skin, mats.hatYellow)
    worker.position.set(-0.55, 0.16, 0.28)
    group.add(worker)

    const van = buildUtilityVan(mats.amber, mats.wall, mats.darkMetal)
    van.scale.setScalar(0.68)
    van.position.set(0.55, 0.16, -0.42)
    van.rotation.y = -0.4
    group.add(van)

    // Water supply scene
    const waterScene = new THREE.Group()
    const pipe = new THREE.Mesh(new THREE.CylinderGeometry(0.14, 0.14, 1.45, 16), mats.waterBlue)
    pipe.rotation.z = Math.PI / 2
    pipe.position.set(0, 0.32, 0.35)
    waterScene.add(pipe)
    const valve = new THREE.Mesh(new THREE.TorusGeometry(0.16, 0.04, 8, 16), mats.danger)
    valve.position.set(0, 0.52, 0.35)
    waterScene.add(valve)
    group.add(waterScene)

    // Roads scene
    const roadsScene = new THREE.Group()
    const patch = new THREE.Mesh(new THREE.BoxGeometry(1.15, 0.08, 0.65), mats.road)
    patch.position.set(0, 0.2, 0.32)
    roadsScene.add(patch)
    for (const cx of [-0.45, 0.45]) {
      const cone = new THREE.Mesh(new THREE.ConeGeometry(0.12, 0.34, 8), mats.amber)
      cone.position.set(cx, 0.36, 0.38)
      roadsScene.add(cone)
    }
    group.add(roadsScene)

    // Lighting scene
    const lightingScene = new THREE.Group()
    const pole = new THREE.Mesh(new THREE.CylinderGeometry(0.05, 0.06, 1.65, 8), mats.darkMetal)
    pole.position.set(0.1, 0.96, 0.25)
    lightingScene.add(pole)
    const lamp = new THREE.Mesh(new THREE.SphereGeometry(0.16, 12, 12), mats.amber)
    lamp.position.set(0.32, 1.75, 0.25)
    lightingScene.add(lamp)
    group.add(lightingScene)

    // Sanitation scene
    const sanitationScene = new THREE.Group()
    const grate = new THREE.Mesh(new THREE.BoxGeometry(0.95, 0.1, 0.7), mats.darkMetal)
    grate.position.set(0, 0.21, 0.35)
    sanitationScene.add(grate)
    const bin = new THREE.Mesh(new THREE.CylinderGeometry(0.2, 0.18, 0.52, 12), mats.emerald)
    bin.position.set(0.35, 0.42, 0.38)
    sanitationScene.add(bin)
    group.add(sanitationScene)

    // Environment scene
    const envScene = new THREE.Group()
    const planter = new THREE.Mesh(new THREE.BoxGeometry(1.05, 0.22, 0.65), mats.wallAlt)
    planter.position.set(0, 0.27, 0.32)
    envScene.add(planter)
    const bush = new THREE.Mesh(new THREE.IcosahedronGeometry(0.32, 0), mats.emerald)
    bush.position.set(0, 0.62, 0.32)
    envScene.add(bush)
    group.add(envScene)

    animParts.fieldGroups = {
      water: waterScene,
      roads: roadsScene,
      lighting: lightingScene,
      sanitation: sanitationScene,
      environment: envScene,
    }

    const beacon = new THREE.Mesh(new THREE.OctahedronGeometry(0.16, 0), beaconMat)
    beacon.position.set(0, 1.9, 0)
    group.add(beacon)
    animParts.floater = beacon
  } else if (id === 'evidence_verification') {
    // 3D Camera + floating photo frame + GPS pin
    const camBody = new THREE.Mesh(new THREE.BoxGeometry(0.95, 0.62, 0.52), mats.darkMetal)
    camBody.position.set(-0.22, 0.68, -0.05)
    camBody.castShadow = true
    group.add(camBody)

    const lens = new THREE.Mesh(new THREE.CylinderGeometry(0.24, 0.26, 0.36, 18), mats.glass)
    lens.rotation.x = Math.PI / 2
    lens.position.set(-0.22, 0.68, 0.3)
    group.add(lens)

    const photo = new THREE.Mesh(new THREE.BoxGeometry(0.55, 0.72, 0.05), mats.wall)
    photo.position.set(0.55, 0.92, 0.12)
    photo.rotation.y = -0.32
    photo.castShadow = true
    group.add(photo)

    const gpsPin = new THREE.Mesh(new THREE.ConeGeometry(0.18, 0.48, 12), beaconMat)
    gpsPin.rotation.x = Math.PI
    gpsPin.position.set(0.55, 1.62, 0.12)
    group.add(gpsPin)
    animParts.floater = gpsPin
  } else if (id === 'officer_approval') {
    // Officer workstation desk + seated officer + hovering Verification Shield
    const desk = new THREE.Mesh(new THREE.BoxGeometry(1.38, 0.14, 0.72), mats.wallAlt)
    desk.position.set(0, 0.58, -0.1)
    desk.castShadow = true
    group.add(desk)

    const monitor = new THREE.Mesh(new THREE.BoxGeometry(0.76, 0.46, 0.06), mats.darkMetal)
    monitor.position.set(0, 0.96, -0.25)
    group.add(monitor)

    const officer = buildPersonFigure(mats.brandTeal, mats.skin)
    officer.position.set(0, 0.16, 0.48)
    group.add(officer)

    const shield = new THREE.Mesh(new THREE.OctahedronGeometry(0.32, 0), beaconMat)
    shield.scale.set(0.9, 1.15, 0.38)
    shield.position.set(0, 1.72, -0.1)
    group.add(shield)
    animParts.shield = shield
    animParts.floater = shield
  } else if (id === 'citizen_notification') {
    // Citizen figure + upright smartphone + verified completion ring
    const citizen = buildPersonFigure(mats.emerald, mats.skin)
    citizen.position.set(-0.42, 0.16, 0.1)
    group.add(citizen)

    const phone = new THREE.Mesh(new THREE.BoxGeometry(0.58, 1.05, 0.08), mats.darkMetal)
    phone.position.set(0.42, 0.76, 0.02)
    phone.rotation.y = -0.25
    phone.castShadow = true
    group.add(phone)

    const ring = new THREE.Mesh(new THREE.TorusGeometry(0.32, 0.06, 8, 24), beaconMat)
    ring.position.set(0.42, 1.62, 0.02)
    group.add(ring)
    animParts.floater = ring
  }

  return {
    group,
    beaconMat,
    haloMat,
    haloMesh,
    animParts,
    hitTargets: tagHits(group, id),
  }
}
