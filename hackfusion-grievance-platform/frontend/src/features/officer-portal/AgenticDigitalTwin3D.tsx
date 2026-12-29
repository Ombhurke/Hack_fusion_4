import React, { useEffect, useRef, useState } from 'react'
import * as THREE from 'three'
import {
  STATE_VISUALS,
  WORKFLOW_STATIONS,
  type StationId,
  type StationRuntimeState,
} from './agenticEventMapper'
import {
  buildSmartCityBackdrop,
  buildStationModel,
  createCityMaterials,
  type FieldCategory,
  type StationBuildResult,
} from './digitalTwinStations'

interface AgenticDigitalTwin3DProps {
  stationStates: Record<StationId, StationRuntimeState>
  selectedStationId: StationId
  onSelectStation: (id: StationId) => void
  fieldCategory?: FieldCategory
  reducedMotion?: boolean
}

function isWebGLSupported(): boolean {
  try {
    const c = document.createElement('canvas')
    return Boolean(window.WebGLRenderingContext && (c.getContext('webgl2') || c.getContext('webgl')))
  } catch {
    return false
  }
}

export const AgenticDigitalTwin3D: React.FC<AgenticDigitalTwin3DProps> = ({
  stationStates,
  selectedStationId,
  onSelectStation,
  fieldCategory = 'water',
  reducedMotion = false,
}) => {
  const mountRef = useRef<HTMLDivElement | null>(null)
  const [viewMode, setViewMode] = useState<'3d' | '2d'>(() =>
    typeof window !== 'undefined' && isWebGLSupported() ? '3d' : '2d',
  )
  const [paused, setPaused] = useState(false)
  const [hoveredStation, setHoveredStation] = useState<{
    id: StationId
    x: number
    y: number
  } | null>(null)
  const [focusSignal, setFocusSignal] = useState(0)
  const [resetSignal, setResetSignal] = useState(0)

  const stateRef = useRef(stationStates)
  const selectedRef = useRef(selectedStationId)
  const onSelectRef = useRef(onSelectStation)
  const categoryRef = useRef<FieldCategory>(fieldCategory)
  const reducedRef = useRef(reducedMotion)
  const pausedRef = useRef(paused)

  useEffect(() => { stateRef.current = stationStates }, [stationStates])
  useEffect(() => { selectedRef.current = selectedStationId }, [selectedStationId])
  useEffect(() => { onSelectRef.current = onSelectStation }, [onSelectStation])
  useEffect(() => { categoryRef.current = fieldCategory }, [fieldCategory])
  useEffect(() => { reducedRef.current = reducedMotion }, [reducedMotion])
  useEffect(() => { pausedRef.current = paused }, [paused])

  useEffect(() => {
    if (viewMode !== '3d') return
    const container = mountRef.current
    if (!container) return

    const isDark = document.documentElement.dataset.theme === 'graphite'
    const width = Math.max(container.clientWidth, 320)
    const height = Math.max(container.clientHeight, 340)

    const scene = new THREE.Scene()
    scene.fog = new THREE.FogExp2(isDark ? 0x17191c : 0xe9f3fc, 0.013)

    const camera = new THREE.PerspectiveCamera(37, width / height, 0.1, 160)
    const camTarget = new THREE.Vector3(0, 0.6, 0.2)
    let targetYaw = 0.05
    let targetPitch = 0.56
    let targetDist = 19.2
    let curYaw = targetYaw
    let curPitch = targetPitch
    let curDist = targetDist
    const curLook = camTarget.clone()

    let renderer: THREE.WebGLRenderer
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
    } catch {
      queueMicrotask(() => setViewMode('2d'))
      return
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    renderer.setSize(width, height)
    renderer.shadowMap.enabled = true
    renderer.shadowMap.type = THREE.PCFSoftShadowMap
    container.appendChild(renderer.domElement)
    renderer.domElement.style.display = 'block'
    renderer.domElement.style.width = '100%'
    renderer.domElement.style.height = '100%'

    // Architectural Daylight
    const hemi = new THREE.HemisphereLight(
      isDark ? 0x7aa6ba : 0xf7fbff,
      isDark ? 0x1e2125 : 0xb8d1e7,
      1.1,
    )
    scene.add(hemi)

    const key = new THREE.DirectionalLight(0xffffff, 1.45)
    key.position.set(13, 22, 13)
    key.castShadow = true
    key.shadow.mapSize.set(1024, 1024)
    key.shadow.camera.near = 2
    key.shadow.camera.far = 60
    key.shadow.camera.left = -13
    key.shadow.camera.right = 13
    key.shadow.camera.top = 13
    key.shadow.camera.bottom = -13
    scene.add(key)

    const rim = new THREE.DirectionalLight(isDark ? 0x8ac7d7 : 0x0e7490, 0.55)
    rim.position.set(-15, 10, -11)
    scene.add(rim)

    const mats = createCityMaterials(isDark)
    scene.add(buildSmartCityBackdrop(isDark, mats))

    // Build all 9 recognizable workflow stations
    const hitTargets: THREE.Object3D[] = []
    const builtStations = new Map<StationId, StationBuildResult>()
    for (const meta of WORKFLOW_STATIONS) {
      const built = buildStationModel(meta.id, meta.pos, mats)
      scene.add(built.group)
      builtStations.set(meta.id, built)
      hitTargets.push(...built.hitTargets)
    }

    // Curved connection paths + traveling signal pulses driven strictly by real backend state
    const pulses: Array<{
      curve: THREE.QuadraticBezierCurve3
      mesh: THREE.Mesh
      tubeMat: THREE.MeshBasicMaterial
      fromId: StationId
      toId: StationId
      offset: number
    }> = []

    for (let i = 0; i < WORKFLOW_STATIONS.length - 1; i++) {
      const a = WORKFLOW_STATIONS[i]
      const b = WORKFLOW_STATIONS[i + 1]
      const start = new THREE.Vector3(a.pos[0], 0.82, a.pos[2])
      const end = new THREE.Vector3(b.pos[0], 0.82, b.pos[2])
      const mid = start.clone().lerp(end, 0.5)
      mid.y += 1.15
      const curve = new THREE.QuadraticBezierCurve3(start, mid, end)
      const tubeMat = new THREE.MeshBasicMaterial({
        color: isDark ? 0x6ea8bc : 0x1d5b79,
        transparent: true,
        opacity: 0.25,
      })
      const tube = new THREE.Mesh(new THREE.TubeGeometry(curve, 24, 0.036, 6, false), tubeMat)
      scene.add(tube)

      const pulse = new THREE.Mesh(
        new THREE.SphereGeometry(0.115, 10, 10),
        new THREE.MeshBasicMaterial({ color: 0x06b6d4 }),
      )
      scene.add(pulse)
      pulses.push({ curve, mesh: pulse, tubeMat, fromId: a.id, toId: b.id, offset: i * 0.13 })
    }

    // Contractor rejection / reassignment detour arc (Discovery <-> Comms)
    const discMeta = WORKFLOW_STATIONS.find((s) => s.id === 'contractor_discovery')!
    const commMeta = WORKFLOW_STATIONS.find((s) => s.id === 'contractor_comms')!
    const detourCurve = new THREE.QuadraticBezierCurve3(
      new THREE.Vector3(commMeta.pos[0], 1.5, commMeta.pos[2]),
      new THREE.Vector3((commMeta.pos[0] + discMeta.pos[0]) / 2, 3.2, (commMeta.pos[2] + discMeta.pos[2]) / 2),
      new THREE.Vector3(discMeta.pos[0], 1.1, discMeta.pos[2]),
    )
    const detourMat = new THREE.MeshBasicMaterial({ color: 0xd9822b, transparent: true, opacity: 0.8 })
    const detourTube = new THREE.Mesh(new THREE.TubeGeometry(detourCurve, 24, 0.045, 6, false), detourMat)
    detourTube.visible = false
    scene.add(detourTube)

    // Orbit, Pan (Shift/Right-drag), Zoom & Raycast Hover/Click
    const raycaster = new THREE.Raycaster()
    const pointer = new THREE.Vector2()
    let dragging = false
    let panning = false
    let moved = false
    let lastX = 0
    let lastY = 0

    const onPointerDown = (e: PointerEvent) => {
      dragging = true
      panning = e.button === 2 || e.shiftKey
      moved = false
      lastX = e.clientX
      lastY = e.clientY
    }
    const onPointerMove = (e: PointerEvent) => {
      const rect = renderer.domElement.getBoundingClientRect()
      if (dragging) {
        const dx = e.clientX - lastX
        const dy = e.clientY - lastY
        if (Math.abs(dx) + Math.abs(dy) > 3) moved = true
        lastX = e.clientX
        lastY = e.clientY
        if (panning) {
          camTarget.x = THREE.MathUtils.clamp(camTarget.x - dx * 0.018, -8, 8)
          camTarget.z = THREE.MathUtils.clamp(camTarget.z - dy * 0.018, -5, 5)
        } else {
          targetYaw -= dx * 0.0065
          targetPitch = THREE.MathUtils.clamp(targetPitch + dy * 0.0055, 0.25, 1.28)
        }
        return
      }
      pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1
      pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1
      raycaster.setFromCamera(pointer, camera)
      const hits = raycaster.intersectObjects(hitTargets, false)
      if (hits.length > 0) {
        const sid = hits[0].object.userData.stationId as StationId | undefined
        if (sid) {
          setHoveredStation({ id: sid, x: e.clientX - rect.left, y: e.clientY - rect.top })
          renderer.domElement.style.cursor = 'pointer'
          return
        }
      }
      setHoveredStation(null)
      renderer.domElement.style.cursor = 'grab'
    }
    const onPointerUp = (e: PointerEvent) => {
      const wasMoved = moved
      dragging = false
      panning = false
      if (wasMoved) return
      const rect = renderer.domElement.getBoundingClientRect()
      pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1
      pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1
      raycaster.setFromCamera(pointer, camera)
      const hits = raycaster.intersectObjects(hitTargets, false)
      if (hits.length > 0) {
        const sid = hits[0].object.userData.stationId as StationId | undefined
        if (sid) onSelectRef.current(sid)
      }
    }
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      targetDist = THREE.MathUtils.clamp(targetDist + e.deltaY * 0.011, 8.5, 27)
    }
    const onContextMenu = (e: MouseEvent) => e.preventDefault()

    renderer.domElement.addEventListener('pointerdown', onPointerDown)
    renderer.domElement.addEventListener('pointermove', onPointerMove)
    renderer.domElement.addEventListener('pointerup', onPointerUp)
    renderer.domElement.addEventListener('pointerleave', () => setHoveredStation(null))
    renderer.domElement.addEventListener('wheel', onWheel, { passive: false })
    renderer.domElement.addEventListener('contextmenu', onContextMenu)

    if (focusSignal > 0) {
      const meta = WORKFLOW_STATIONS.find((s) => s.id === selectedRef.current)
      if (meta) {
        camTarget.set(meta.pos[0], 0.9, meta.pos[2])
        targetDist = 10.6
      }
    }
    if (resetSignal > 0) {
      targetYaw = 0.05
      targetPitch = 0.56
      targetDist = 19.2
      camTarget.set(0, 0.6, 0.2)
    }

    const resizeObs = new ResizeObserver(() => {
      const w = Math.max(container.clientWidth, 260)
      const h = Math.max(container.clientHeight, 280)
      camera.aspect = w / h
      camera.updateProjectionMatrix()
      renderer.setSize(w, h)
    })
    resizeObs.observe(container)

    let rafId = 0
    let elapsed = 0
    let lastTime = performance.now()

    const animate = (now: number) => {
      rafId = requestAnimationFrame(animate)
      const dt = Math.min((now - lastTime) / 1000, 0.05)
      lastTime = now
      if (!pausedRef.current && !reducedRef.current) elapsed += dt

      curYaw += (targetYaw - curYaw) * 0.08
      curPitch += (targetPitch - curPitch) * 0.08
      curDist += (targetDist - curDist) * 0.08
      curLook.lerp(camTarget, 0.08)

      camera.position.set(
        curLook.x + Math.sin(curYaw) * Math.cos(curPitch) * curDist,
        curLook.y + Math.sin(curPitch) * curDist,
        curLook.z + Math.cos(curYaw) * Math.cos(curPitch) * curDist,
      )
      camera.lookAt(curLook)

      const states = stateRef.current
      const selId = selectedRef.current
      const cat = categoryRef.current
      const rm = reducedRef.current || pausedRef.current

      for (const [id, built] of builtStations.entries()) {
        const st = states[id]
        const spec = STATE_VISUALS[st?.state || 'idle']
        const isActive = st?.state !== 'idle'
        const isSel = id === selId

        built.beaconMat.color.setHex(spec.colorHex)
        built.beaconMat.emissive.setHex(spec.colorHex)
        built.beaconMat.emissiveIntensity = isActive ? 0.85 : 0.25
        built.haloMat.opacity = isSel ? 0.95 : isActive ? 0.48 : 0.16
        built.haloMat.color.setHex(isSel ? 0x06b6d4 : spec.colorHex)
        built.haloMesh.scale.setScalar(isSel ? 1.09 : 1)

        if (!rm) {
          if (built.animParts.spinner) built.animParts.spinner.rotation.y = elapsed * (isActive ? 1.4 : 0.45)
          if (built.animParts.floater) built.animParts.floater.rotation.y = elapsed * 0.85
          if (built.animParts.scanBar) built.animParts.scanBar.position.y = 0.85 + Math.sin(elapsed * 2.4) * 0.35
        }

        // Category-specific Field Operations 3D scene switcher
        if (built.animParts.fieldGroups) {
          for (const key of Object.keys(built.animParts.fieldGroups) as FieldCategory[]) {
            built.animParts.fieldGroups[key].visible = key === cat
          }
        }

        // Contractor rejection visual on map pins
        if (built.animParts.contractorMarkers && id === 'contractor_discovery') {
          const isRejected =
            states.contractor_comms?.contractorResponse?.toUpperCase() === 'REJECTED'
          built.animParts.contractorMarkers.forEach((pin, idx) => {
            const mat = pin.material as THREE.MeshStandardMaterial
            if (isRejected && idx === 0) {
              mat.color.setHex(0xdc2626)
              mat.emissive?.setHex(0xef4444)
            } else if (isRejected && idx === 1) {
              mat.color.setHex(0xd9822b)
              mat.emissive?.setHex(0xf59e0b)
            }
          })
        }
      }

      // Show rejection/fallback detour arc ONLY when real backend response is REJECTED
      detourTube.visible =
        states.contractor_comms?.contractorResponse?.toUpperCase() === 'REJECTED'

      for (const p of pulses) {
        const fromActive = states[p.fromId]?.state !== 'idle'
        const toActive = states[p.toId]?.state !== 'idle'
        p.mesh.visible = fromActive || toActive
        p.tubeMat.opacity = p.mesh.visible ? 0.55 : 0.18
        if (p.mesh.visible) {
          const progress = rm ? 0.5 : (elapsed * 0.36 + p.offset) % 1
          p.curve.getPointAt(progress, p.mesh.position)
        }
      }

      renderer.render(scene, camera)
    }
    rafId = requestAnimationFrame(animate)

    return () => {
      cancelAnimationFrame(rafId)
      renderer.domElement.removeEventListener('pointerdown', onPointerDown)
      renderer.domElement.removeEventListener('pointermove', onPointerMove)
      renderer.domElement.removeEventListener('pointerup', onPointerUp)
      renderer.domElement.removeEventListener('wheel', onWheel)
      renderer.domElement.removeEventListener('contextmenu', onContextMenu)
      resizeObs.disconnect()
      scene.traverse((obj) => {
        if (obj instanceof THREE.Mesh) {
          obj.geometry.dispose()
          if (Array.isArray(obj.material)) obj.material.forEach((m) => m.dispose())
          else obj.material.dispose()
        }
      })
      renderer.dispose()
      if (renderer.domElement.parentNode === container) container.removeChild(renderer.domElement)
    }
  }, [viewMode, focusSignal, resetSignal])

  const hoveredMeta = hoveredStation
    ? WORKFLOW_STATIONS.find((s) => s.id === hoveredStation.id)
    : null
  const hoveredState = hoveredStation ? stationStates[hoveredStation.id] : null

  return (
    <div className="relative flex flex-col overflow-hidden rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] shadow-sm">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]/75 px-4 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span className="h-2 w-2 rounded-full bg-cyan-500" aria-hidden="true" />
          <span className="font-semibold text-[var(--ls-ink)]">
            {viewMode === '3d' ? '3D Civic Operations Digital Twin' : '2D Workflow Map (Fallback)'}
          </span>
          <span className="rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2 py-0.5 font-mono text-[10px] font-semibold uppercase text-[var(--ls-brand)]">
            Scene: {fieldCategory}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {viewMode === '3d' ? (
            <>
              <button
                type="button"
                onClick={() => setPaused((v) => !v)}
                className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
              >
                {paused ? 'Resume' : 'Pause'}
              </button>
              <button
                type="button"
                onClick={() => setFocusSignal((n) => n + 1)}
                className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
              >
                Focus Selected
              </button>
              <button
                type="button"
                onClick={() => setResetSignal((n) => n + 1)}
                className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
              >
                Reset View
              </button>
            </>
          ) : null}
          <button
            type="button"
            onClick={() => setViewMode((m) => (m === '3d' ? '2d' : '3d'))}
            className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-brand)] hover:bg-[var(--ls-hover)]"
          >
            {viewMode === '3d' ? '2D View' : '3D View'}
          </button>
        </div>
      </div>

      {/* 3D Viewport or Accessible 2D Grid */}
      {viewMode === '3d' ? (
        <div className="relative">
          <div
            ref={mountRef}
            className="h-[360px] w-full cursor-grab active:cursor-grabbing sm:h-[430px] lg:h-[470px]"
            aria-label="Interactive 3D smart civic city showing 9 operational grievance stations"
          />
          {hoveredStation && hoveredMeta && hoveredState ? (
            <div
              className="pointer-events-none absolute z-20 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)]/95 px-3 py-2 text-xs shadow-lg backdrop-blur-md"
              style={{
                left: Math.min(hoveredStation.x + 12, 520),
                top: Math.max(hoveredStation.y - 54, 10),
              }}
            >
              <p className="font-semibold text-[var(--ls-ink)]">
                0{hoveredMeta.order} · {hoveredMeta.label}
              </p>
              <p className="text-[11px] text-[var(--ls-muted)]">
                {STATE_VISUALS[hoveredState.state].label} · {hoveredState.eventCount} event(s)
              </p>
            </div>
          ) : null}
          <p className="pointer-events-none absolute bottom-2 left-3 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)]/80 px-2.5 py-0.5 font-mono text-[10px] text-[var(--ls-muted)] backdrop-blur-sm">
            Drag to orbit · Shift+drag to pan · Scroll to zoom · Click any station
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-2.5 p-4 sm:grid-cols-3">
          {WORKFLOW_STATIONS.map((meta) => {
            const st = stationStates[meta.id]
            const spec = STATE_VISUALS[st.state]
            const active = meta.id === selectedStationId
            return (
              <button
                key={meta.id}
                type="button"
                onClick={() => onSelectStation(meta.id)}
                className={`flex flex-col items-start gap-1 rounded-xl border p-3 text-left transition ${
                  active
                    ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)] shadow-xs'
                    : 'border-[var(--ls-divider)] bg-[var(--ls-canvas)] hover:border-[var(--ls-brand)]/50'
                }`}
              >
                <div className="flex w-full items-center justify-between gap-2">
                  <span className="font-mono text-[10px] font-bold text-[var(--ls-muted)]">
                    0{meta.order}
                  </span>
                  <span className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${spec.badgeClass}`}>
                    {spec.icon} {spec.label}
                  </span>
                </div>
                <span className="text-xs font-semibold text-[var(--ls-ink)]">{meta.label}</span>
                <span className="text-[11px] text-[var(--ls-muted)]">{meta.role}</span>
              </button>
            )
          })}
        </div>
      )}

      {/* Stage Stepper + Accessible Station Selector */}
      <div className="flex items-center gap-1.5 overflow-x-auto border-t border-[var(--ls-divider)] bg-[var(--ls-canvas)]/80 px-3 py-2">
        {WORKFLOW_STATIONS.map((meta) => {
          const st = stationStates[meta.id]
          const spec = STATE_VISUALS[st.state]
          const isSel = meta.id === selectedStationId
          return (
            <button
              key={meta.id}
              type="button"
              onClick={() => onSelectStation(meta.id)}
              aria-pressed={isSel}
              className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium transition ${
                isSel
                  ? 'border-[#0e7490] bg-[#0e7490] text-white'
                  : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] hover:border-[var(--ls-brand)]'
              }`}
            >
              <span aria-hidden="true">{spec.icon}</span>
              <span>
                {meta.order}. {meta.shortLabel}
              </span>
              {st.eventCount > 0 ? (
                <span className="font-mono text-[10px] opacity-85">({st.eventCount})</span>
              ) : null}
            </button>
          )
        })}
      </div>
    </div>
  )
}

export default AgenticDigitalTwin3D
