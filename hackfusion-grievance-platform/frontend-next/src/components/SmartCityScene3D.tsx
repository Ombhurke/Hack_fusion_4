'use client'
import React, { useEffect, useRef, useState } from 'react'
import * as THREE from 'three'

interface SmartCityScene3DProps {
  className?: string
}

interface PaletteColors {
  bg: number
  islandTop: number
  islandSide: number
  islandBase: number
  road: number
  sidewalk: number
  lane: number
  buildingMain: number
  buildingAlt: number
  buildingGlass: number
  buildingRoof: number
  accent: number
  accentBright: number
  water: number
  park: number
  treeDark: number
  treeLight: number
  trunk: number
  lampPost: number
  lampGlow: number
  markerWarn: number
  markerOk: number
  markerInfo: number
  fog: number
  ambient: number
  hemiSky: number
  hemiGround: number
  keyLight: number
  rimLight: number
}

function getPalette(isDark: boolean): PaletteColors {
  if (isDark) {
    return {
      bg: 0x17191c,
      islandTop: 0x252b33,
      islandSide: 0x1c2128,
      islandBase: 0x14181e,
      road: 0x1b2026,
      sidewalk: 0x333c47,
      lane: 0x8ac7d7,
      buildingMain: 0x2f3a47,
      buildingAlt: 0x27303b,
      buildingGlass: 0x4b778b,
      buildingRoof: 0x3c4a5a,
      accent: 0x8ac7d7,
      accentBright: 0xb2e3f0,
      water: 0x2d7d9a,
      park: 0x244237,
      treeDark: 0x2a5a47,
      treeLight: 0x3c7a5f,
      trunk: 0x4b3b30,
      lampPost: 0x6f7f8f,
      lampGlow: 0xf4ce83,
      markerWarn: 0xf4ce83,
      markerOk: 0x8ed7aa,
      markerInfo: 0x8ac7d7,
      fog: 0x17191c,
      ambient: 0x8ba3b8,
      hemiSky: 0x6e9ab0,
      hemiGround: 0x1e2125,
      keyLight: 0xfff5e4,
      rimLight: 0x8ac7d7,
    }
  }
  return {
    bg: 0xe6f2fc,
    islandTop: 0xddebf7,
    islandSide: 0xc2d8ec,
    islandBase: 0xa4c2de,
    road: 0x384d63,
    sidewalk: 0xf1f7fd,
    lane: 0xf0f8ff,
    buildingMain: 0xf8fbff,
    buildingAlt: 0xe9f2fb,
    buildingGlass: 0x6fa6c7,
    buildingRoof: 0xd7e6f4,
    accent: 0x1d5b79,
    accentBright: 0x2d7fa3,
    water: 0x3b8fb8,
    park: 0xbce0cb,
    treeDark: 0x3a7d5c,
    treeLight: 0x5ca07a,
    trunk: 0x7b6352,
    lampPost: 0x2e4a66,
    lampGlow: 0xffc86b,
    markerWarn: 0xd9822b,
    markerOk: 0x206444,
    markerInfo: 0x1d5b79,
    fog: 0xe6f2fc,
    ambient: 0xffffff,
    hemiSky: 0xf4faff,
    hemiGround: 0xaecae2,
    keyLight: 0xfffcf5,
    rimLight: 0x5ca8cc,
  }
}

function isWebGLAvailable(): boolean {
  try {
    const canvas = document.createElement('canvas')
    return Boolean(
      window.WebGLRenderingContext &&
        (canvas.getContext('webgl2') || canvas.getContext('webgl')),
    )
  } catch {
    return false
  }
}

export const SmartCityScene3D: React.FC<SmartCityScene3DProps> = ({ className = '' }) => {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [webglFailed, setWebglFailed] = useState(() =>
    typeof window === 'undefined' ? true : !isWebGLAvailable(),
  )
  const [activeLayer, setActiveLayer] = useState<'all' | 'water' | 'roads' | 'lighting'>('all')
  const activeLayerRef = useRef<'all' | 'water' | 'roads' | 'lighting'>('all')

  useEffect(() => {
    activeLayerRef.current = activeLayer
  }, [activeLayer])

  useEffect(() => {
    const container = containerRef.current
    if (!container || webglFailed) return

    const reducedMotion =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches

    let currentDark = document.documentElement.dataset.theme === 'graphite'
    let palette = getPalette(currentDark)

    const width = Math.max(container.clientWidth, 320)
    const height = Math.max(container.clientHeight, 320)

    const scene = new THREE.Scene()
    scene.fog = new THREE.FogExp2(palette.fog, 0.018)

    const aspect = width / height
    const frustum = 14.2
    const camera = new THREE.OrthographicCamera(
      (-frustum * aspect) / 2,
      (frustum * aspect) / 2,
      frustum / 2,
      -frustum / 2,
      0.1,
      120,
    )
    const baseCamPos = new THREE.Vector3(18, 15.5, 18)
    camera.position.copy(baseCamPos)
    camera.lookAt(0, 0.8, 0)

    let renderer: THREE.WebGLRenderer
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: 'high-performance',
      })
    } catch {
      queueMicrotask(() => setWebglFailed(true))
      return
    }

    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    renderer.setSize(width, height)
    renderer.shadowMap.enabled = true
    renderer.shadowMap.type = THREE.PCFSoftShadowMap
    renderer.toneMapping = THREE.ACESFilmicToneMapping
    renderer.toneMappingExposure = 1.06

    container.appendChild(renderer.domElement)
    renderer.domElement.style.display = 'block'
    renderer.domElement.style.width = '100%'
    renderer.domElement.style.height = '100%'
    renderer.domElement.setAttribute('aria-hidden', 'true')

    // Lights
    const hemiLight = new THREE.HemisphereLight(palette.hemiSky, palette.hemiGround, 0.95)
    scene.add(hemiLight)

    const keyLight = new THREE.DirectionalLight(palette.keyLight, 1.45)
    keyLight.position.set(14, 22, 12)
    keyLight.castShadow = true
    keyLight.shadow.mapSize.width = 1024
    keyLight.shadow.mapSize.height = 1024
    keyLight.shadow.camera.near = 2
    keyLight.shadow.camera.far = 55
    keyLight.shadow.camera.left = -12
    keyLight.shadow.camera.right = 12
    keyLight.shadow.camera.top = 12
    keyLight.shadow.camera.bottom = -12
    keyLight.shadow.bias = -0.0008
    scene.add(keyLight)

    const rimLight = new THREE.DirectionalLight(palette.rimLight, 0.55)
    rimLight.position.set(-14, 10, -12)
    scene.add(rimLight)

    // Root city group
    const city = new THREE.Group()
    scene.add(city)

    // Shared materials (tracked for theme switching & disposal)
    const matIslandTop = new THREE.MeshStandardMaterial({ color: palette.islandTop, roughness: 0.85, metalness: 0.04 })
    const matIslandSide = new THREE.MeshStandardMaterial({ color: palette.islandSide, roughness: 0.9, metalness: 0.05 })
    const matIslandBase = new THREE.MeshStandardMaterial({ color: palette.islandBase, roughness: 0.92, metalness: 0.08 })
    const matRoad = new THREE.MeshStandardMaterial({ color: palette.road, roughness: 0.82, metalness: 0.08 })
    const matSidewalk = new THREE.MeshStandardMaterial({ color: palette.sidewalk, roughness: 0.88, metalness: 0.02 })
    const matLane = new THREE.MeshBasicMaterial({ color: palette.lane, transparent: true, opacity: 0.72 })
    const matBldgMain = new THREE.MeshStandardMaterial({ color: palette.buildingMain, roughness: 0.65, metalness: 0.05 })
    const matBldgAlt = new THREE.MeshStandardMaterial({ color: palette.buildingAlt, roughness: 0.7, metalness: 0.06 })
    const matGlass = new THREE.MeshStandardMaterial({
      color: palette.buildingGlass,
      roughness: 0.18,
      metalness: 0.45,
      transparent: true,
      opacity: 0.88,
    })
    const matRoof = new THREE.MeshStandardMaterial({ color: palette.buildingRoof, roughness: 0.72, metalness: 0.08 })
    const matAccent = new THREE.MeshStandardMaterial({ color: palette.accent, roughness: 0.4, metalness: 0.25 })
    const matWater = new THREE.MeshStandardMaterial({
      color: palette.water,
      roughness: 0.14,
      metalness: 0.35,
      transparent: true,
      opacity: 0.9,
    })
    const matPark = new THREE.MeshStandardMaterial({ color: palette.park, roughness: 0.95, metalness: 0 })
    const matTreeDark = new THREE.MeshStandardMaterial({ color: palette.treeDark, roughness: 0.9, metalness: 0 })
    const matTreeLight = new THREE.MeshStandardMaterial({ color: palette.treeLight, roughness: 0.9, metalness: 0 })
    const matTrunk = new THREE.MeshStandardMaterial({ color: palette.trunk, roughness: 0.95, metalness: 0 })
    const matLampPost = new THREE.MeshStandardMaterial({ color: palette.lampPost, roughness: 0.45, metalness: 0.6 })
    const matLampGlow = new THREE.MeshStandardMaterial({
      color: palette.lampGlow,
      emissive: palette.lampGlow,
      emissiveIntensity: 1.4,
      roughness: 0.2,
    })

    const matMarkerWater = new THREE.MeshStandardMaterial({
      color: palette.markerInfo,
      emissive: palette.markerInfo,
      emissiveIntensity: 0.5,
      roughness: 0.25,
    })
    const matMarkerRoad = new THREE.MeshStandardMaterial({
      color: palette.markerWarn,
      emissive: palette.markerWarn,
      emissiveIntensity: 0.5,
      roughness: 0.25,
    })
    const matMarkerOk = new THREE.MeshStandardMaterial({
      color: palette.markerOk,
      emissive: palette.markerOk,
      emissiveIntensity: 0.55,
      roughness: 0.25,
    })

    // 1. Isometric Island Platform (tiered slab)
    const islandTop = new THREE.Mesh(new THREE.BoxGeometry(11.6, 0.55, 11.6), matIslandTop)
    islandTop.position.y = -0.275
    islandTop.receiveShadow = true
    city.add(islandTop)

    const islandMid = new THREE.Mesh(new THREE.BoxGeometry(11.1, 0.65, 11.1), matIslandSide)
    islandMid.position.y = -0.875
    islandMid.receiveShadow = true
    city.add(islandMid)

    const islandBot = new THREE.Mesh(new THREE.BoxGeometry(10.3, 0.35, 10.3), matIslandBase)
    islandBot.position.y = -1.375
    city.add(islandBot)

    // 2. Sidewalks & Cross-Road Network
    const roadNS = new THREE.Mesh(new THREE.BoxGeometry(1.7, 0.04, 11.2), matRoad)
    roadNS.position.set(-0.3, 0.02, 0)
    roadNS.receiveShadow = true
    city.add(roadNS)

    const roadEW = new THREE.Mesh(new THREE.BoxGeometry(11.2, 0.04, 1.7), matRoad)
    roadEW.position.set(0, 0.022, 0.6)
    roadEW.receiveShadow = true
    city.add(roadEW)

    const sidewalkStrip1 = new THREE.Mesh(new THREE.BoxGeometry(2.15, 0.06, 11.25), matSidewalk)
    sidewalkStrip1.position.set(-0.3, 0.008, 0)
    sidewalkStrip1.receiveShadow = true
    city.add(sidewalkStrip1)

    const sidewalkStrip2 = new THREE.Mesh(new THREE.BoxGeometry(11.25, 0.06, 2.15), matSidewalk)
    sidewalkStrip2.position.set(0, 0.009, 0.6)
    sidewalkStrip2.receiveShadow = true
    city.add(sidewalkStrip2)

    // Dashed road lane markings
    for (let i = -4.6; i <= 4.6; i += 1.1) {
      if (Math.abs(i - 0.6) < 1.1) continue
      const dashNS = new THREE.Mesh(new THREE.BoxGeometry(0.08, 0.01, 0.55), matLane)
      dashNS.position.set(-0.3, 0.048, i)
      city.add(dashNS)
    }
    for (let i = -4.6; i <= 4.6; i += 1.1) {
      if (Math.abs(i + 0.3) < 1.1) continue
      const dashEW = new THREE.Mesh(new THREE.BoxGeometry(0.55, 0.01, 0.08), matLane)
      dashEW.position.set(i, 0.05, 0.6)
      city.add(dashEW)
    }

    // 3. Centerpiece Municipal Civic Hall (NE Quadrant)
    const hallGroup = new THREE.Group()
    hallGroup.position.set(2.85, 0, -2.55)

    const hallPlaza = new THREE.Mesh(new THREE.BoxGeometry(4.1, 0.14, 4.1), matSidewalk)
    hallPlaza.position.y = 0.07
    hallPlaza.receiveShadow = true
    hallGroup.add(hallPlaza)

    const hallPlinth = new THREE.Mesh(new THREE.BoxGeometry(3.3, 0.3, 2.9), matRoof)
    hallPlinth.position.y = 0.29
    hallPlinth.castShadow = true
    hallPlinth.receiveShadow = true
    hallGroup.add(hallPlinth)

    const hallBody = new THREE.Mesh(new THREE.BoxGeometry(2.9, 1.55, 2.45), matBldgMain)
    hallBody.position.y = 1.2
    hallBody.castShadow = true
    hallBody.receiveShadow = true
    hallGroup.add(hallBody)

    // Glass atrium band
    const hallGlass = new THREE.Mesh(new THREE.BoxGeometry(2.94, 0.68, 2.49), matGlass)
    hallGlass.position.y = 1.25
    hallGroup.add(hallGlass)

    // Colonnade pillars on front
    for (let x = -1.1; x <= 1.1; x += 0.55) {
      const col = new THREE.Mesh(new THREE.CylinderGeometry(0.08, 0.09, 1.48, 12), matBldgMain)
      col.position.set(x, 1.18, 1.28)
      col.castShadow = true
      hallGroup.add(col)
    }

    // Cornice & stepped modern civic dome
    const hallCornice = new THREE.Mesh(new THREE.BoxGeometry(3.15, 0.2, 2.7), matAccent)
    hallCornice.position.y = 2.08
    hallCornice.castShadow = true
    hallGroup.add(hallCornice)

    const domeDrum = new THREE.Mesh(new THREE.CylinderGeometry(0.95, 1.05, 0.42, 24), matBldgAlt)
    domeDrum.position.y = 2.38
    domeDrum.castShadow = true
    hallGroup.add(domeDrum)

    const dome = new THREE.Mesh(
      new THREE.SphereGeometry(0.86, 24, 14, 0, Math.PI * 2, 0, Math.PI / 2),
      matAccent,
    )
    dome.position.y = 2.58
    dome.castShadow = true
    hallGroup.add(dome)

    const spire = new THREE.Mesh(new THREE.CylinderGeometry(0.03, 0.05, 0.95, 8), matLampPost)
    spire.position.y = 3.8
    hallGroup.add(spire)

    const beaconOrb = new THREE.Mesh(new THREE.SphereGeometry(0.11, 14, 14), matMarkerOk)
    beaconOrb.position.y = 4.32
    hallGroup.add(beaconOrb)

    city.add(hallGroup)

    // 4. City Buildings Helper (with recessed window strips + rooftop details)
    const addBuilding = (
      x: number,
      z: number,
      w: number,
      d: number,
      h: number,
      useAlt = false,
      addSolar = false,
    ) => {
      const g = new THREE.Group()
      g.position.set(x, 0, z)

      const base = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), useAlt ? matBldgAlt : matBldgMain)
      base.position.y = h / 2
      base.castShadow = true
      base.receiveShadow = true
      g.add(base)

      // Horizontal window ribbons
      const floors = Math.max(1, Math.floor(h / 0.65))
      for (let f = 1; f <= floors; f++) {
        const yPos = f * (h / (floors + 0.6))
        if (yPos > h - 0.28) continue
        const band = new THREE.Mesh(new THREE.BoxGeometry(w + 0.03, 0.16, d + 0.03), matGlass)
        band.position.y = yPos
        g.add(band)
      }

      // Roof cap parapet
      const roof = new THREE.Mesh(new THREE.BoxGeometry(w + 0.08, 0.12, d + 0.08), matRoof)
      roof.position.y = h + 0.06
      roof.castShadow = true
      g.add(roof)

      if (addSolar) {
        const panel = new THREE.Mesh(new THREE.BoxGeometry(w * 0.62, 0.05, d * 0.45), matAccent)
        panel.position.set(0, h + 0.22, 0)
        panel.rotation.x = 0.22
        panel.castShadow = true
        g.add(panel)
      } else {
        const hvac = new THREE.Mesh(new THREE.BoxGeometry(w * 0.28, 0.18, d * 0.28), matRoof)
        hvac.position.set(-w * 0.16, h + 0.2, -d * 0.12)
        g.add(hvac)
      }

      city.add(g)
    }

    // NW Urban District
    addBuilding(-3.6, -3.5, 1.5, 1.5, 3.1, false, true)
    addBuilding(-2.2, -4.1, 1.25, 1.25, 2.1, true, false)
    addBuilding(-4.1, -1.75, 1.35, 1.4, 2.45, true, true)
    addBuilding(-2.4, -2.0, 1.2, 1.2, 1.65, false, false)

    // SE Commercial / Public Utility District
    addBuilding(2.4, 3.6, 1.5, 1.45, 2.6, false, true)
    addBuilding(4.1, 3.2, 1.2, 1.4, 1.9, true, false)
    addBuilding(3.8, 2.05, 1.15, 0.9, 1.4, false, false)

    // 5. Water Supply Tower (Municipal Water Infrastructure — SW edge)
    const waterGroup = new THREE.Group()
    waterGroup.position.set(-3.9, 0, 3.65)
    for (const [lx, lz] of [
      [-0.36, -0.36],
      [0.36, -0.36],
      [-0.36, 0.36],
      [0.36, 0.36],
    ]) {
      const leg = new THREE.Mesh(new THREE.CylinderGeometry(0.06, 0.08, 1.9, 8), matLampPost)
      leg.position.set(lx, 0.95, lz)
      leg.castShadow = true
      waterGroup.add(leg)
    }
    const tank = new THREE.Mesh(new THREE.CylinderGeometry(0.68, 0.62, 1.05, 20), matWater)
    tank.position.y = 2.35
    tank.castShadow = true
    waterGroup.add(tank)

    const tankRim = new THREE.Mesh(new THREE.TorusGeometry(0.68, 0.05, 8, 24), matAccent)
    tankRim.rotation.x = Math.PI / 2
    tankRim.position.y = 2.86
    waterGroup.add(tankRim)

    const tankCap = new THREE.Mesh(new THREE.ConeGeometry(0.72, 0.38, 20), matRoof)
    tankCap.position.y = 3.06
    waterGroup.add(tankCap)
    city.add(waterGroup)

    // 6. Park Plaza & Circular Fountain (SW Quadrant)
    const park = new THREE.Mesh(new THREE.BoxGeometry(3.2, 0.08, 2.65), matPark)
    park.position.set(-2.6, 0.04, 3.3)
    park.receiveShadow = true
    city.add(park)

    const fountainRim = new THREE.Mesh(new THREE.CylinderGeometry(0.66, 0.72, 0.22, 24), matSidewalk)
    fountainRim.position.set(-2.35, 0.16, 2.95)
    fountainRim.castShadow = true
    city.add(fountainRim)

    const fountainWater = new THREE.Mesh(new THREE.CylinderGeometry(0.54, 0.54, 0.16, 24), matWater)
    fountainWater.position.set(-2.35, 0.21, 2.95)
    city.add(fountainWater)

    // 7. Trees helper
    const addTree = (x: number, z: number, scale = 1) => {
      const t = new THREE.Group()
      t.position.set(x, 0, z)
      const trunk = new THREE.Mesh(new THREE.CylinderGeometry(0.06 * scale, 0.09 * scale, 0.52 * scale, 7), matTrunk)
      trunk.position.y = 0.26 * scale
      trunk.castShadow = true
      t.add(trunk)

      const foliage1 = new THREE.Mesh(new THREE.IcosahedronGeometry(0.38 * scale, 0), matTreeDark)
      foliage1.position.set(0, 0.72 * scale, 0)
      foliage1.castShadow = true
      t.add(foliage1)

      const foliage2 = new THREE.Mesh(new THREE.IcosahedronGeometry(0.28 * scale, 0), matTreeLight)
      foliage2.position.set(0.14 * scale, 0.94 * scale, -0.06 * scale)
      foliage2.castShadow = true
      t.add(foliage2)

      city.add(t)
    }

    addTree(-1.6, 2.35, 0.95)
    addTree(-3.4, 2.3, 1.05)
    addTree(-1.6, 4.1, 0.85)
    addTree(1.2, -4.3, 0.9)
    addTree(4.65, -4.2, 0.82)
    addTree(4.6, -1.05, 0.9)
    addTree(1.3, 2.25, 0.85)
    addTree(4.75, 4.35, 0.78)

    // 8. Streetlights
    const lampCoords: Array<[number, number]> = [
      [-1.18, -3.2],
      [0.62, -1.2],
      [-1.18, 2.0],
      [0.62, 3.6],
      [-3.1, -0.25],
      [2.5, 1.48],
      [-2.1, 1.48],
    ]
    for (const [lx, lz] of lampCoords) {
      const pole = new THREE.Mesh(new THREE.CylinderGeometry(0.03, 0.04, 0.95, 6), matLampPost)
      pole.position.set(lx, 0.48, lz)
      city.add(pole)
      const globe = new THREE.Mesh(new THREE.SphereGeometry(0.09, 10, 10), matLampGlow)
      globe.position.set(lx, 1.0, lz)
      city.add(globe)
    }

    // 9. Moving Miniature Civic Vehicles
    const createCar = (color: number, scaleX = 0.56, scaleZ = 0.32) => {
      const car = new THREE.Group()
      const bodyMat = new THREE.MeshStandardMaterial({ color, roughness: 0.35, metalness: 0.25 })
      const chassis = new THREE.Mesh(new THREE.BoxGeometry(scaleX, 0.18, scaleZ), bodyMat)
      chassis.position.y = 0.13
      chassis.castShadow = true
      car.add(chassis)
      const cabin = new THREE.Mesh(new THREE.BoxGeometry(scaleX * 0.58, 0.14, scaleZ * 0.86), matSidewalk)
      cabin.position.set(-0.03, 0.27, 0)
      car.add(cabin)
      return car
    }

    const car1 = createCar(palette.accentBright)
    const car2 = createCar(0x206444, 0.68, 0.34)
    const car3 = createCar(0xd9822b)
    city.add(car1, car2, car3)

    // 10. Curved Telemetry Arcs connecting civic infrastructure → Municipal Hall
    const arcEndpoints: Array<{ start: THREE.Vector3; mat: THREE.Material; group: 'water' | 'roads' | 'lighting' }> = [
      { start: new THREE.Vector3(-3.9, 3.2, 3.65), mat: matMarkerWater, group: 'water' },
      { start: new THREE.Vector3(-3.6, 3.3, -3.5), mat: matMarkerRoad, group: 'roads' },
      { start: new THREE.Vector3(2.4, 2.8, 3.6), mat: matMarkerOk, group: 'lighting' },
    ]
    const hallTarget = new THREE.Vector3(2.85, 4.25, -2.55)
    const pulses: Array<{ curve: THREE.QuadraticBezierCurve3; mesh: THREE.Mesh; speed: number; offset: number; group: string }> = []

    for (const [idx, ep] of arcEndpoints.entries()) {
      const mid = ep.start.clone().lerp(hallTarget, 0.5)
      mid.y = Math.max(ep.start.y, hallTarget.y) + 1.9 + idx * 0.35
      const curve = new THREE.QuadraticBezierCurve3(ep.start, mid, hallTarget)
      const tubeGeo = new THREE.TubeGeometry(curve, 36, 0.028, 6, false)
      const tubeMat = new THREE.MeshBasicMaterial({
        color: idx === 0 ? palette.markerInfo : idx === 1 ? palette.markerWarn : palette.markerOk,
        transparent: true,
        opacity: 0.48,
      })
      const tube = new THREE.Mesh(tubeGeo, tubeMat)
      tube.userData.layer = ep.group
      city.add(tube)

      const pulseMesh = new THREE.Mesh(new THREE.SphereGeometry(0.11, 12, 12), ep.mat)
      pulseMesh.userData.layer = ep.group
      city.add(pulseMesh)
      pulses.push({ curve, mesh: pulseMesh, speed: 0.28 + idx * 0.06, offset: idx * 0.33, group: ep.group })
    }

    // 11. Floating 3D Service Pin Markers
    const pins: Array<{ group: THREE.Group; baseY: number; phase: number; layer: string }> = []
    const addPin = (x: number, y: number, z: number, mat: THREE.Material, layer: string, phase: number) => {
      const g = new THREE.Group()
      g.position.set(x, y, z)
      const diamond = new THREE.Mesh(new THREE.OctahedronGeometry(0.24, 0), mat)
      diamond.castShadow = true
      g.add(diamond)
      const ring = new THREE.Mesh(new THREE.TorusGeometry(0.36, 0.03, 8, 24), mat)
      ring.rotation.x = Math.PI / 2
      ring.position.y = -0.35
      g.add(ring)
      city.add(g)
      pins.push({ group: g, baseY: y, phase, layer })
    }

    addPin(-3.9, 3.85, 3.65, matMarkerWater, 'water', 0)
    addPin(-0.3, 1.35, 0.6, matMarkerRoad, 'roads', 1.4)
    addPin(2.4, 3.5, 3.6, matMarkerOk, 'lighting', 2.6)
    addPin(2.85, 4.95, -2.55, matMarkerOk, 'all', 0.8)

    // Pointer parallax state
    const targetRot = { x: 0, y: 0 }
    const currentRot = { x: 0, y: 0 }

    const onPointerMove = (e: PointerEvent) => {
      if (reducedMotion) return
      const rect = container.getBoundingClientRect()
      const nx = (e.clientX - rect.left) / rect.width - 0.5
      const ny = (e.clientY - rect.top) / rect.height - 0.5
      targetRot.y = THREE.MathUtils.clamp(nx * 0.32, -0.22, 0.22)
      targetRot.x = THREE.MathUtils.clamp(ny * 0.14, -0.1, 0.1)
    }
    const onPointerLeave = () => {
      targetRot.x = 0
      targetRot.y = 0
    }
    container.addEventListener('pointermove', onPointerMove)
    container.addEventListener('pointerleave', onPointerLeave)

    // Theme observer
    const applyTheme = (dark: boolean) => {
      palette = getPalette(dark)
      if (scene.fog instanceof THREE.FogExp2) scene.fog.color.setHex(palette.fog)
      hemiLight.color.setHex(palette.hemiSky)
      hemiLight.groundColor.setHex(palette.hemiGround)
      rimLight.color.setHex(palette.rimLight)
      matIslandTop.color.setHex(palette.islandTop)
      matIslandSide.color.setHex(palette.islandSide)
      matIslandBase.color.setHex(palette.islandBase)
      matRoad.color.setHex(palette.road)
      matSidewalk.color.setHex(palette.sidewalk)
      matLane.color.setHex(palette.lane)
      matBldgMain.color.setHex(palette.buildingMain)
      matBldgAlt.color.setHex(palette.buildingAlt)
      matGlass.color.setHex(palette.buildingGlass)
      matRoof.color.setHex(palette.buildingRoof)
      matAccent.color.setHex(palette.accent)
      matWater.color.setHex(palette.water)
      matPark.color.setHex(palette.park)
      matLampPost.color.setHex(palette.lampPost)
      matLampGlow.color.setHex(palette.lampGlow)
      matLampGlow.emissive.setHex(palette.lampGlow)
    }

    const themeObserver = new MutationObserver(() => {
      const nextDark = document.documentElement.dataset.theme === 'graphite'
      if (nextDark !== currentDark) {
        currentDark = nextDark
        applyTheme(nextDark)
      }
    })
    themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme'],
    })

    // ResizeObserver
    const resizeObserver = new ResizeObserver(() => {
      const w = Math.max(container.clientWidth, 240)
      const h = Math.max(container.clientHeight, 240)
      const a = w / h
      camera.left = (-frustum * a) / 2
      camera.right = (frustum * a) / 2
      camera.top = frustum / 2
      camera.bottom = -frustum / 2
      camera.updateProjectionMatrix()
      renderer.setSize(w, h)
    })
    resizeObserver.observe(container)

    // Animation loop
    let rafId = 0
    const clock = new THREE.Clock()

    const renderFrame = (elapsed: number) => {
      // Smooth parallax rotation
      currentRot.x += (targetRot.x - currentRot.x) * 0.06
      currentRot.y += (targetRot.y - currentRot.y) * 0.06
      const gentleDrift = reducedMotion ? 0 : Math.sin(elapsed * 0.25) * 0.08
      city.rotation.y = currentRot.y + gentleDrift
      city.rotation.x = currentRot.x

      // Moving cars on road lanes
      const t1 = ((elapsed * 0.16) % 1) * 10.6 - 5.3
      car1.position.set(t1, 0.03, 0.96)
      car1.rotation.y = 0

      const t2 = 5.3 - ((elapsed * 0.13 + 0.3) % 1) * 10.6
      car2.position.set(t2, 0.03, 0.24)
      car2.rotation.y = Math.PI

      const t3 = ((elapsed * 0.19 + 0.5) % 1) * 10.6 - 5.3
      car3.position.set(-0.66, 0.03, t3)
      car3.rotation.y = -Math.PI / 2

      // Floating beacons & active layer emphasis
      const filter = activeLayerRef.current
      for (const p of pins) {
        const bob = reducedMotion ? 0 : Math.sin(elapsed * 2.2 + p.phase) * 0.16
        p.group.position.y = p.baseY + bob
        p.group.rotation.y = elapsed * 0.9 + p.phase
        const highlighted = filter === 'all' || p.layer === 'all' || p.layer === filter
        p.group.scale.setScalar(highlighted ? (filter === p.layer ? 1.25 : 1) : 0.65)
      }

      // Telemetry pulses along arcs
      for (const pulse of pulses) {
        const progress = (elapsed * pulse.speed + pulse.offset) % 1
        pulse.curve.getPointAt(progress, pulse.mesh.position)
        const visible = filter === 'all' || pulse.group === filter
        pulse.mesh.visible = visible
      }

      // Beacon orb gentle pulse
      const s = reducedMotion ? 1 : 1 + Math.sin(elapsed * 3.1) * 0.18
      beaconOrb.scale.setScalar(s)

      renderer.render(scene, camera)
    }

    if (reducedMotion) {
      renderFrame(0.6)
    } else {
      const animate = () => {
        rafId = requestAnimationFrame(animate)
        renderFrame(clock.getElapsedTime())
      }
      animate()
    }

    return () => {
      cancelAnimationFrame(rafId)
      container.removeEventListener('pointermove', onPointerMove)
      container.removeEventListener('pointerleave', onPointerLeave)
      themeObserver.disconnect()
      resizeObserver.disconnect()
      scene.traverse((obj) => {
        if (obj instanceof THREE.Mesh) {
          obj.geometry.dispose()
          if (Array.isArray(obj.material)) {
            obj.material.forEach((m) => m.dispose())
          } else {
            obj.material.dispose()
          }
        }
      })
      renderer.dispose()
      if (renderer.domElement.parentNode === container) {
        container.removeChild(renderer.domElement)
      }
    }
  }, [webglFailed])

  if (webglFailed) {
    return (
      <div
        className={`relative flex h-[380px] w-full items-center justify-center overflow-hidden rounded-3xl border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] sm:h-[440px] ${className}`}
      >
        <div className="ls-grid-bg absolute inset-0 opacity-70" aria-hidden="true" />
        <div className="relative space-y-2 px-6 text-center">
          <div className="mx-auto inline-flex h-12 w-12 items-center justify-center rounded-2xl bg-[var(--ls-brand)] text-[var(--ls-on-brand)] shadow-md">
            <svg viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="currentColor" strokeWidth={1.7} aria-hidden="true">
              <path d="M3 21h18M5 21V9l7-4 7 4v12M9 21v-6h6v6" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <p className="text-sm font-semibold text-[var(--ls-ink)]">Smart Civic Ecosystem</p>
          <p className="text-xs text-[var(--ls-muted)]">Water · Roads · Lighting · Municipal Operations</p>
        </div>
      </div>
    )
  }

  return (
    <div
      className={`group relative overflow-hidden rounded-3xl border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]/80 shadow-[0_28px_70px_-28px_rgba(18,38,58,0.3)] ${className}`}
    >
      {/* Interactive layer filter pills floating top-left */}
      <div className="absolute left-3 top-3 z-20 flex flex-wrap items-center gap-1.5 sm:left-4 sm:top-4">
        {(
          [
            { id: 'all', label: 'All Layers' },
            { id: 'water', label: 'Water' },
            { id: 'roads', label: 'Roads' },
            { id: 'lighting', label: 'Civic Ops' },
          ] as const
        ).map((item) => {
          const active = activeLayer === item.id
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setActiveLayer(item.id)}
              className={`rounded-full px-2.5 py-1 text-[11px] font-semibold backdrop-blur-md transition ${
                active
                  ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)] shadow-xs'
                  : 'border border-[var(--ls-divider)] bg-[var(--ls-surface)]/80 text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface)]'
              }`}
            >
              {item.label}
            </button>
          )
        })}
      </div>

      {/* Live WebGL status indicator */}
      <div className="pointer-events-none absolute right-3 top-3 z-20 hidden items-center gap-1.5 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)]/80 px-2.5 py-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--ls-ink-secondary)] backdrop-blur-md sm:inline-flex sm:right-4 sm:top-4">
        <span className="h-1.5 w-1.5 rounded-full bg-[var(--ls-state-success-fg)]" />
        <span>Interactive 3D</span>
      </div>

      {/* WebGL Canvas mount */}
      <div
        ref={containerRef}
        className="h-[340px] w-full cursor-grab active:cursor-grabbing sm:h-[420px] lg:h-[470px]"
      />

      {/* Bottom floating telemetry HUD */}
      <div className="pointer-events-none absolute bottom-3 left-3 right-3 z-20 flex flex-wrap items-center justify-between gap-2 sm:bottom-4 sm:left-4 sm:right-4">
        <div className="inline-flex items-center gap-2 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)]/88 px-3 py-1.5 text-[11px] font-medium text-[var(--ls-ink)] shadow-xs backdrop-blur-md">
          <span className="h-2 w-2 rounded-full bg-[var(--ls-brand)]" />
          <span>Citizen → Municipal Routing</span>
        </div>
        <div className="inline-flex items-center gap-1.5 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)]/88 px-3 py-1.5 font-mono text-[10px] font-semibold text-[var(--ls-state-success-fg)] shadow-xs backdrop-blur-md">
          <span>Move cursor to tilt</span>
        </div>
      </div>
    </div>
  )
}

export default SmartCityScene3D
