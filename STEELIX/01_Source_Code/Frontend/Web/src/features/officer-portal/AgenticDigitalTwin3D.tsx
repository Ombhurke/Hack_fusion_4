import React, { useEffect, useRef, useState } from 'react'
import gsap from 'gsap'
import * as THREE from 'three'
import {
  STATE_VISUALS,
  WORKFLOW_STATIONS,
  trackWorkflowCompletions,
  type StationId,
  type StationRuntimeState,
} from './agenticEventMapper'
import {
  buildStationModel,
  createStationMaterials,
  type StationBuildResult,
} from './digitalTwinStations'
import { addStageProgress, createRouteFill } from './digitalTwinProgress'
import { createPlayback } from './workflowPlayback'
import type { SharedDomainEvent } from './agenticApi'

interface AgenticDigitalTwin3DProps {
  stationStates: Record<StationId, StationRuntimeState>
  caseId: string | null
  liveEvents: readonly SharedDomainEvent[]
  replaying: boolean
  selectedStationId: StationId | null
  onSelectStation: (id: StationId) => void
  hasRejection?: boolean
  /** In words, what the case waits for. */
  nextAction?: string | null
  reducedMotion?: boolean
  onToggleFullscreen?: () => void
  isFullscreen?: boolean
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
  caseId,
  liveEvents,
  replaying,
  selectedStationId,
  onSelectStation,
  hasRejection = false,
  nextAction = null,
  reducedMotion = false,
  onToggleFullscreen,
  isFullscreen = false,
}) => {
  const mountRef = useRef<HTMLDivElement | null>(null)
  const [viewMode, setViewMode] = useState<'3d' | '2d'>(() =>
    typeof window !== 'undefined' && isWebGLSupported() ? '3d' : '2d',
  )
  const [paused, setPaused] = useState(false)
  const [showRoutes, setShowRoutes] = useState(true)
  const [showComms, setShowComms] = useState(true)
  const [showLabels, setShowLabels] = useState(true)
  const [hoveredStation, setHoveredStation] = useState<{
    id: StationId
    x: number
    y: number
  } | null>(null)
  const [focusSignal, setFocusSignal] = useState(0)
  const [resetSignal, setResetSignal] = useState(0)

  const stateRef = useRef(stationStates)
  const liveRef = useRef({ caseId, liveEvents, replaying })
  const selectedRef = useRef(selectedStationId)
  const onSelectRef = useRef(onSelectStation)
  const rejectionRef = useRef(hasRejection)
  const routesRef = useRef(showRoutes)
  const commsRef = useRef(showComms)
  const labels = useRef(new Map<StationId, HTMLButtonElement>())
  const reducedRef = useRef(reducedMotion)
  const pausedRef = useRef(paused)

  useEffect(() => { stateRef.current = stationStates }, [stationStates])
  useEffect(() => { liveRef.current = { caseId, liveEvents, replaying } }, [caseId, liveEvents, replaying])
  useEffect(() => { selectedRef.current = selectedStationId }, [selectedStationId])
  useEffect(() => { onSelectRef.current = onSelectStation }, [onSelectStation])
  useEffect(() => { rejectionRef.current = hasRejection }, [hasRejection])
  useEffect(() => { routesRef.current = showRoutes }, [showRoutes])
  useEffect(() => { commsRef.current = showComms }, [showComms])

  useEffect(() => { reducedRef.current = reducedMotion }, [reducedMotion])
  useEffect(() => { pausedRef.current = paused }, [paused])

  const focusRef = useRef<(() => void) | null>(null)
  const resetRef = useRef<(() => void) | null>(null)

  useEffect(() => {
    if (focusSignal > 0) focusRef.current?.()
  }, [focusSignal])

  useEffect(() => {
    if (resetSignal > 0) resetRef.current?.()
  }, [resetSignal])

  useEffect(() => {
    if (viewMode !== '3d') return
    const container = mountRef.current
    if (!container) return

    const isDark = document.documentElement.dataset.theme === 'graphite'
    const width = Math.max(container.clientWidth, 320)
    const height = Math.max(container.clientHeight, 340)

    const scene = new THREE.Scene()
    scene.fog = new THREE.FogExp2(isDark ? 0x17191c : 0xe9f3fc, 0.013)

    const camera = new THREE.PerspectiveCamera(26, width / height, 0.1, 160)
    const camTarget = new THREE.Vector3(0, 0.72, 0.35)
    let targetYaw = 0
    let targetPitch = 0.78
    const overviewDistance = () => Math.max(17.3, 36 / camera.aspect)
    let overview = true
    let targetDist = overviewDistance()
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
    renderer.shadowMap.type = THREE.PCFShadowMap
    container.appendChild(renderer.domElement)
    renderer.domElement.style.display = 'block'
    renderer.domElement.style.width = '100%'
    renderer.domElement.style.height = '100%'

    // Architectural Daylight
    const hemi = new THREE.HemisphereLight(
      isDark ? 0x7aa6ba : 0xf7fbff,
      isDark ? 0x1e2125 : 0xb8d1e7,
      1.65,
    )
    scene.add(hemi)

    const key = new THREE.DirectionalLight(0xffffff, 2.25)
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

    const mats = createStationMaterials(isDark)
    // Build all 9 recognizable workflow stations
    const hitTargets: THREE.Object3D[] = []
    const builtStations = new Map<StationId, StationBuildResult>()
    const showProgress = new Map<StationId, ReturnType<typeof addStageProgress>>()
    for (const meta of WORKFLOW_STATIONS) {
      const built = buildStationModel(meta.id, meta.pos, mats)
      scene.add(built.group)
      builtStations.set(meta.id, built)
      showProgress.set(meta.id, addStageProgress(built.group))
      hitTargets.push(...built.hitTargets)
    }

    // Curved connection paths + traveling signal pulses driven strictly by real backend state
    const pulses: Array<{
      curve: THREE.QuadraticBezierCurve3
      mesh: THREE.Mesh<THREE.SphereGeometry, THREE.MeshBasicMaterial>
      tubeMat: THREE.MeshBasicMaterial
      fromId: StationId
      toId: StationId
      offset: number
      fill: ReturnType<typeof createRouteFill>
    }> = []

    for (let i = 0; i < WORKFLOW_STATIONS.length - 1; i++) {
      const a = WORKFLOW_STATIONS[i]
      const b = WORKFLOW_STATIONS[i + 1]
      const start = new THREE.Vector3(a.pos[0], 0.1, a.pos[2])
      const end = new THREE.Vector3(b.pos[0], 0.1, b.pos[2])
      const mid = start.clone().lerp(end, 0.5)
      mid.y += 0.06
      const curve = new THREE.QuadraticBezierCurve3(start, mid, end)
      const tubeMat = new THREE.MeshBasicMaterial({
        color: isDark ? 0x6ea8bc : 0x1d5b79,
        transparent: true,
        opacity: 0.25,
      })
      const tube = new THREE.Mesh(new THREE.TubeGeometry(curve, 24, 0.036, 6, false), tubeMat)
      scene.add(tube)
      const arrow = new THREE.Mesh(new THREE.ConeGeometry(0.135, 0.3, 12), tubeMat)
      curve.getPointAt(0.5, arrow.position)
      arrow.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), curve.getTangentAt(0.5))
      scene.add(arrow)

      const pulse = new THREE.Mesh(
        new THREE.SphereGeometry(0.115, 10, 10),
        new THREE.MeshBasicMaterial({ color: 0x06b6d4 }),
      )
      scene.add(pulse)
      const fill = createRouteFill(curve)
      scene.add(fill.mesh)
      pulses.push({ fill, curve, mesh: pulse, tubeMat, fromId: a.id, toId: b.id, offset: i * 0.13 })
    }

    // Contractor rejection / reassignment detour arc (Discovery <-> Comms)
    const discMeta = WORKFLOW_STATIONS.find((s) => s.id === 'contractor_discovery')!
    const commMeta = WORKFLOW_STATIONS.find((s) => s.id === 'acceptance')!
    const detourCurve = new THREE.QuadraticBezierCurve3(
      new THREE.Vector3(commMeta.pos[0], 1.5, commMeta.pos[2]),
      new THREE.Vector3((commMeta.pos[0] + discMeta.pos[0]) / 2, 2.5, -4.5),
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
      renderer.domElement.setPointerCapture(e.pointerId)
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
      overview = false
      targetDist = THREE.MathUtils.clamp(targetDist + e.deltaY * 0.011, 5, Math.max(35, overviewDistance()))
    }
    const onContextMenu = (e: MouseEvent) => e.preventDefault()

    renderer.domElement.addEventListener('pointerdown', onPointerDown)
    renderer.domElement.addEventListener('pointermove', onPointerMove)
    renderer.domElement.addEventListener('pointerup', onPointerUp)
    renderer.domElement.addEventListener('pointerleave', () => setHoveredStation(null))
    renderer.domElement.addEventListener('wheel', onWheel, { passive: false })
    renderer.domElement.addEventListener('contextmenu', onContextMenu)

    // Expose smooth GSAP camera focus/reset without rebuilding WebGL context
    focusRef.current = () => {
      const meta = WORKFLOW_STATIONS.find((s) => s.id === selectedRef.current)
      if (!meta) return
      gsap.to(camTarget, { x: meta.pos[0], y: 0.9, z: meta.pos[2], overwrite: true, duration: reducedRef.current ? 0 : 0.65, ease: 'power3.out' })
      overview = false
      targetDist = 8.6
    }
    resetRef.current = () => {
      overview = true
      targetYaw = 0
      targetPitch = 0.78
      targetDist = overviewDistance()
      gsap.to(camTarget, { x: 0, y: 0.72, z: 0.35, overwrite: true, duration: reducedRef.current ? 0 : 0.65, ease: 'power3.out' })
    }

    const resizeObs = new ResizeObserver(() => {
      const w = Math.max(container.clientWidth, 260)
      const h = Math.max(container.clientHeight, 280)
      camera.aspect = w / h
      camera.updateProjectionMatrix()
      if (overview) targetDist = overviewDistance()
      renderer.setSize(w, h)
    })
    resizeObs.observe(container)

    const projected = new THREE.Vector3()
    const receiveCompletions = trackWorkflowCompletions()
    const playback = createPlayback()
    const completionStarts = new Map<StationId, number>()
    let previousLive: typeof liveRef.current | undefined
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
      camera.updateMatrixWorld()

      const states = stateRef.current
      const selId = selectedRef.current
      const rm = reducedRef.current || pausedRef.current
      const live = liveRef.current
      if (rm || previousLive?.caseId !== live.caseId) completionStarts.clear()
      if (previousLive !== live) {
        const completed = receiveCompletions(live.caseId, live.liveEvents, live.replaying)
        // A stage that is already full only pulses again. A new one is filled by the playback below.
        if (!rm) for (const id of completed) if (playback.stage(id).fill === 1) completionStarts.set(id, elapsed)
        previousLive = live
      }
      const playSeconds = reducedRef.current ? Infinity : pausedRef.current ? 0 : dt
      for (const id of playback.step(live.caseId, (stage) => states[stage].state === 'completed', playSeconds)) {
        if (!rm) completionStarts.set(id, elapsed)
      }

      for (const [id, built] of builtStations.entries()) {
        const st = states[id]
        const spec = STATE_VISUALS[st?.state || 'idle']
        const isActive = st?.state !== 'idle'
        const isSel = id === selId
        const start = completionStarts.get(id)
        const age = start === undefined ? -1 : elapsed - start
        if (age >= 1.4) completionStarts.delete(id)
        const emphasis = age >= 0 && age < 0.8 ? Math.sin((age / 0.8) * Math.PI) : 0
        built.group.position.y = emphasis * 0.22
        built.group.scale.setScalar(1 + emphasis * 0.07)

        const { fill } = playback.stage(id)
        const underWay = ['processing', 'waiting', 'review_required', 'failed'].includes(st.state)
        showProgress.get(id)?.(fill, emphasis, underWay ? spec.colorHex : null, st.state === 'processing' && !rm ? elapsed * 1.8 : 0, st.state === 'processing' || rm ? 1 : 0.6 + Math.sin(elapsed * 3) * 0.4, camera.position)
        built.beaconMat.color.setHex(spec.colorHex)
        built.beaconMat.emissive.setHex(spec.colorHex)
        const processing = st.state === 'processing' && !rm
        built.beaconMat.emissiveIntensity = processing ? 0.75 + Math.sin(elapsed * 3) * 0.4 : isActive ? 0.65 : 0.15
        built.beaconMat.emissiveIntensity += emphasis * 1.05
        built.haloMat.opacity = Math.max(emphasis, isSel ? 0.95 : isActive ? 0.48 : 0.16)
        built.haloMat.color.setHex(emphasis > 0 ? STATE_VISUALS.completed.colorHex : isSel ? 0x06b6d4 : spec.colorHex)
        built.haloMesh.scale.setScalar((isSel ? 1.09 : 1) + emphasis * 0.18)

        const label = labels.current.get(id)
        if (label) {
          label.dataset.done = String(fill === 1)
          projected.set(built.group.position.x, 0, built.group.position.z + 1.38).project(camera)
          label.hidden = projected.z > 1 || projected.z < -1 || (!overview && curDist < 10 && !isSel)
          label.style.left = (projected.x + 1) * 50 + '%'
          label.style.top = (1 - projected.y) * 50 + '%'
        }
      }

      // Show rejection/fallback detour arc ONLY when real backend events indicate rejection/timeout/reassignment
      detourTube.visible = commsRef.current && rejectionRef.current

      for (const p of pulses) {
        const isCommPath = ['contractor_comms', 'assignment_notice', 'citizen_notification'].includes(p.toId) || p.fromId === 'contractor_comms'
        const layerOn = isCommPath ? commsRef.current : routesRef.current
        const from = states[p.fromId]
        const to = states[p.toId]
        const origin = from.events.at(-1)
        const destination = to.events.at(-1)
        const sameAssignment = !origin?.assignment_id || !destination?.assignment_id || origin.assignment_id === destination.assignment_id
        const connected = origin && destination && sameAssignment && from.state !== 'failed'
          && Date.parse(origin.occurred_at) <= Date.parse(destination.occurred_at)
        const { route } = playback.stage(p.fromId)
        const completionPulse = route > 0 && route < 1
        p.fill.draw(layerOn ? route : 0)
        p.mesh.visible = layerOn && !rm && (completionPulse || (Boolean(connected) && to.state === 'processing'))
        p.tubeMat.opacity = !layerOn ? 0 : connected ? 0.85 : 0.3
        p.tubeMat.color.setHex(connected ? STATE_VISUALS[to.state].colorHex : 0x7195ac)
        if (p.mesh.visible) {
          p.mesh.material.color.setHex(completionPulse ? STATE_VISUALS.completed.colorHex : 0x06b6d4)
          p.mesh.scale.setScalar(completionPulse ? 1.65 : 1)
          const progress = completionPulse ? route : (elapsed * 0.36 + p.offset) % 1
          p.curve.getPointAt(progress, p.mesh.position)
        }
      }

      renderer.render(scene, camera)
    }
    rafId = requestAnimationFrame(animate)

    return () => {
      cancelAnimationFrame(rafId)
      gsap.killTweensOf(camTarget)
      focusRef.current = null
      resetRef.current = null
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
  }, [viewMode])

  const hoveredMeta = hoveredStation
    ? WORKFLOW_STATIONS.find((s) => s.id === hoveredStation.id)
    : null
  const hoveredState = hoveredStation ? stationStates[hoveredStation.id] : null
  const completedCount = WORKFLOW_STATIONS.filter(({ id }) => stationStates[id].state === 'completed').length

  return (
    <div className="relative flex h-full min-h-0 flex-col overflow-hidden rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] shadow-sm">
      {/* Toolbar */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]/75 px-4 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span className="h-2 w-2 rounded-full bg-cyan-500" aria-hidden="true" />
          <span className="font-semibold text-[var(--ls-ink)]">
            {viewMode === '3d' ? '3D Civic Operations Digital Twin' : '2D Workflow Map (Fallback)'}
          </span>
          <span className="rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2 py-0.5 font-mono text-[10px] font-semibold text-[var(--ls-brand)]">
            {completedCount} of 9 complete
          </span>
          {nextAction ? <span className="text-[var(--ls-ink-secondary)]"><span className="font-semibold text-[var(--ls-ink)]">Next:</span> {nextAction}</span> : null}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {viewMode === '3d' ? (
            <>
              <button
                type="button"
                onClick={() => setShowRoutes((v) => !v)}
                aria-pressed={showRoutes}
                className={`rounded-md border px-2 py-1 text-[10px] font-semibold transition ${
                  showRoutes
                    ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)] text-[var(--ls-brand)]'
                    : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-muted)]'
                }`}
              >
                Routes
              </button>
              <button
                type="button"
                onClick={() => setShowComms((v) => !v)}
                aria-pressed={showComms}
                className={`rounded-md border px-2 py-1 text-[10px] font-semibold transition ${
                  showComms
                    ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)] text-[var(--ls-brand)]'
                    : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-muted)]'
                }`}
              >
                Comms
              </button>
              <button
                type="button"
                onClick={() => setShowLabels((v) => !v)}
                aria-pressed={showLabels}
                className={`rounded-md border px-2 py-1 text-[10px] font-semibold transition ${
                  showLabels
                    ? 'border-cyan-600 bg-cyan-50 text-cyan-800'
                    : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-muted)]'
                }`}
              >
                Labels
              </button>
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
                Focus
              </button>
              <button
                type="button"
                onClick={() => setResetSignal((n) => n + 1)}
                className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
              >
                Reset
              </button>
            </>
          ) : null}
          {onToggleFullscreen ? (
            <button
              type="button"
              onClick={onToggleFullscreen}
              className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
            >
              {isFullscreen ? 'Exit Fullscreen' : 'Fullscreen'}
            </button>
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

      <div aria-hidden="true" className="h-1 shrink-0 bg-[var(--ls-surface-subtle)]">
        <div
          className="h-full bg-[#14896a] transition-[width] duration-700 ease-out"
          style={{ width: `${(completedCount / WORKFLOW_STATIONS.length) * 100}%` }}
        />
      </div>

      {/* 3D Viewport or Accessible 2D Grid */}
      {viewMode === '3d' ? (
        <div className="relative min-h-0 flex-1 overflow-hidden @container">
          <div
            ref={mountRef}
            className="h-full w-full cursor-grab active:cursor-grabbing"
            aria-label="Interactive 3D grievance workflow with nine stations"
          />
          {showLabels && WORKFLOW_STATIONS.map(({ id, order, shortLabel, label }) => {
            const status = STATE_VISUALS[stationStates[id].state]
            return (
              <button
                key={id}
                ref={(node) => {
                  if (node) labels.current.set(id, node)
                  else labels.current.delete(id)
                }}
                type="button"
                aria-label={label + ' · ' + status.label}
                aria-pressed={selectedStationId === id}
                onClick={() => onSelectStation(id)}
                className="group absolute -translate-x-1/2 -translate-y-1/2 whitespace-nowrap transition-colors duration-500 data-[done=true]:border-[#14896a] data-[done=true]:bg-[#e6f5ef] data-[done=true]:text-[#0f5e49] rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2 py-1 text-[11px] font-semibold text-[var(--ls-ink)] shadow-sm aria-pressed:border-[var(--ls-brand)] aria-pressed:bg-[var(--ls-selected)]"
              >
                {stationStates[id].state === 'completed' ? (
                  // The check appears when the animation reaches this stage.
                  <>
                    <span className="hidden group-data-[done=true]:inline">✓</span>
                    <span className="group-data-[done=true]:hidden">○</span>
                  </>
                ) : (
                  <span style={{ color: '#' + status.colorHex.toString(16).padStart(6, '0') }}>{status.icon}</span>
                )}
                {' '}{order}<span className="hidden @[730px]:inline"> · {shortLabel}</span>
              </button>
            )
          })}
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
          <p className="pointer-events-none absolute bottom-2 left-3 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)]/82 px-2.5 py-0.5 font-mono text-[10px] text-[var(--ls-muted)] backdrop-blur-sm">
            Illustrative models · Recorded activity · Drag orbit · Shift+drag pan · Scroll zoom
          </p>
        </div>
      ) : (
        <div className="grid min-h-0 flex-1 grid-cols-1 gap-2.5 overflow-y-auto p-4 sm:grid-cols-3">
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
      <div className="flex items-center gap-1.5 shrink-0 overflow-x-auto border-t border-[var(--ls-divider)] bg-[var(--ls-canvas)]/80 px-3 py-2">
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
                  : st.state === 'completed'
                    ? 'border-[#14896a]/40 bg-[#e6f5ef] text-[#0f5e49] hover:border-[#14896a]'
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
