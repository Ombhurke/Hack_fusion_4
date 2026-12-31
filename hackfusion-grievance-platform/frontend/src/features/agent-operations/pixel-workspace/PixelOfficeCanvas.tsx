import React, { useEffect, useRef, useState } from 'react'
import type {
  LiveOfficeEmployeeState,
  LiveOfficeStationSummary,
  StationId,
} from './liveOfficeApi'
import {
  CORRIDOR_NORTH_Y,
  CORRIDOR_SOUTH_Y,
  OFFICE_STATION_LAYOUT,
  OFFICE_VIEWBOX,
  computeWalkPath,
  getStationLayout,
  type OfficePoint,
} from './officeLayout'

export interface ReplayToolbarSlot {
  isReplayMode: boolean
  isPlaying: boolean
  stepIndex: number
  totalSteps: number
  speed: number
  trackingRef: string
  activeTitle: string
  activeSummary: string
  activeWaitSummary?: string | null
  onToggleReplay: () => void
  onPrev: () => void
  onNext: () => void
  onPlayPause: () => void
  onSpeedChange: (speed: number) => void
  onScrub: (index: number) => void
}

interface PixelOfficeCanvasProps {
  departmentCode: string
  employee: LiveOfficeEmployeeState
  stations: LiveOfficeStationSummary[]
  selectedStationId: StationId
  onSelectStation: (stationId: StationId) => void
  /** Optional station target driven by genuine queued live transition OR read-only replay. */
  animatedStationId?: StationId | null
  animatedActivityLabel?: string | null
  animatedCaseRef?: string | null
  animatedIsWorking?: boolean
  isReplayMode?: boolean
  catchupQueueCount?: number
  activeWaitSummary?: string | null
  replayToolbar?: ReplayToolbarSlot | null
}

function availabilityDotColor(avail: string): string {
  switch (avail) {
    case 'ready':
      return '#2E7D5B'
    case 'not_configured':
    case 'degraded':
      return '#94A3B8'
    default:
      return '#64748B'
  }
}

function workPoseForStation(stationId: StationId, isWorking: boolean): 'typing' | 'reading' | 'presenting' | 'idle' {
  if (!isWorking) return 'idle'
  if (stationId === 'memory' || stationId === 'evidence' || stationId === 'contacts') return 'reading'
  if (stationId === 'officer_review' || stationId === 'feedback' || stationId === 'field_ops') return 'presenting'
  return 'typing'
}

/**
 * Cohesive Pixel Agents–style architectural furniture drawn directly on the office floor
 * (no bordered UI cards — real desks, monitors, chairs, bookshelves, lab bench, Kanban board).
 */
function renderStationScene(
  stationId: StationId,
  x: number,
  y: number,
  w: number,
  h: number,
  isSelected: boolean,
  isTarget: boolean,
  summary?: LiveOfficeStationSummary,
) {
  const cx = x + w / 2
  const ringStroke = isSelected ? '#24586D' : isTarget ? '#2E7D5B' : 'transparent'

  const selectionHalo =
    isSelected || isTarget ? (
      <rect
        x={x - 3}
        y={y - 3}
        width={w + 6}
        height={h + 6}
        rx={8}
        fill={isSelected ? '#24586D' : '#2E7D5B'}
        opacity={isSelected ? 0.1 : 0.08}
        stroke={ringStroke}
        strokeWidth={isSelected ? 2 : 1.5}
        strokeDasharray={isTarget && !isSelected ? '5 3' : undefined}
      />
    ) : null

  let furniture: React.ReactNode = null
  switch (stationId) {
    case 'intake':
      furniture = (
        <g aria-hidden="true">
          <rect x={x + 10} y={y + h - 22} width={30} height={14} rx={2} fill="#8C6D46" opacity={0.5} />
          <rect x={x + 12} y={y + 42} width={w - 24} height={36} fill="#6B7280" stroke="#334155" strokeWidth={2} />
          <rect x={x + 12} y={y + 38} width={w - 24} height={12} fill="#C8A98A" stroke="#785A3C" strokeWidth={1.5} />
          <rect x={cx - 12} y={y + 24} width={24} height={14} rx={3} fill="#334155" />
          <rect x={x + 22} y={y + 26} width={38} height={24} fill="#1E293B" stroke="#0F172A" strokeWidth={2} />
          <rect x={x + 26} y={y + 30} width={30} height={16} fill="#CFE8EF" />
          <rect x={x + 30} y={y + 34} width={16} height={2} fill="#24586D" />
          <rect x={x + 30} y={y + 39} width={22} height={2} fill="#64748B" />
          <rect x={x + w - 46} y={y + 42} width={28} height={20} fill="#F8FAFC" stroke="#475569" strokeWidth={1.5} />
          <rect x={x + w - 42} y={y + 47} width={20} height={3} fill="#24586D" />
          <rect x={x + w - 42} y={y + 53} width={16} height={3} fill="#64748B" />
        </g>
      )
      break
    case 'evidence':
      furniture = (
        <g aria-hidden="true">
          <rect x={x + 6} y={y + 24} width={w - 12} height={h - 32} rx={4} fill="#DCE7EC" stroke="#B6CAD3" strokeWidth={1} />
          <rect x={x + 12} y={y + 44} width={w - 24} height={30} fill="#E2E8F0" stroke="#334155" strokeWidth={2} />
          <rect x={x + 12} y={y + 44} width={w - 24} height={6} fill="#FFFFFF" />
          <rect x={x + 22} y={y + 26} width={8} height={22} fill="#334155" />
          <rect x={x + 16} y={y + 46} width={22} height={6} fill="#0F172A" />
          <rect x={x + 26} y={y + 23} width={14} height={7} fill="#24586D" />
          <rect x={x + 56} y={y + 34} width={32} height={32} fill="#FFFFFF" stroke="#475569" strokeWidth={1.5} />
          <rect x={x + 60} y={y + 39} width={24} height={14} fill="#9FC3CF" />
          <rect x={x + 60} y={y + 57} width={16} height={3} fill="#2E7D5B" />
          <rect x={x + 98} y={y + 38} width={34} height={26} fill="#FEF3C7" stroke="#92400E" strokeWidth={1.5} />
          <rect x={x + 98} y={y + 34} width={14} height={6} fill="#F59E0B" />
          <circle cx={x + 72} cy={y + 84} r={7} fill="#475569" stroke="#1E293B" strokeWidth={1.5} />
        </g>
      )
      break
    case 'memory':
      furniture = (
        <g aria-hidden="true">
          <rect x={x + 6} y={y + 24} width={w - 12} height={h - 30} rx={4} fill="#DDD6CB" opacity={0.65} />
          <rect x={x + 12} y={y + 24} width={w - 24} height={56} fill="#8C6D46" stroke="#4A3721" strokeWidth={2} />
          <rect x={x + 18} y={y + 30} width={w - 36} height={20} fill="#2E2215" />
          <rect x={x + 18} y={y + 54} width={w - 36} height={20} fill="#2E2215" />
          {[0, 1, 2, 3, 4, 5, 6].map((i) => (
            <rect
              key={`t-${i}`}
              x={x + 22 + i * 16}
              y={y + 32}
              width={11}
              height={18}
              fill={i % 4 === 0 ? '#24586D' : i % 4 === 1 ? '#4E7B6E' : i % 4 === 2 ? '#C28E5C' : '#64748B'}
            />
          ))}
          {[0, 1, 2, 3, 4, 5, 6].map((i) => (
            <rect
              key={`b-${i}`}
              x={x + 22 + i * 16}
              y={y + 56}
              width={11}
              height={18}
              fill={i % 3 === 0 ? '#64748B' : i % 3 === 1 ? '#2E7D5B' : '#B45309'}
            />
          ))}
          <rect x={cx - 10} y={y + 84} width={20} height={8} rx={2} fill="#785A3C" />
        </g>
      )
      break
    case 'contacts':
      furniture = (
        <g aria-hidden="true">
          <rect x={x + 14} y={y + 24} width={48} height={28} fill="#D9B99B" stroke="#785A3C" strokeWidth={1.5} />
          <rect x={x + 19} y={y + 29} width={14} height={10} fill="#FEF3C7" />
          <rect x={x + 37} y={y + 31} width={18} height={12} fill="#E0F2FE" />
          <rect x={x + 72} y={y + 24} width={64} height={58} fill="#CBD5E1" stroke="#334155" strokeWidth={2} />
          <rect x={x + 78} y={y + 30} width={52} height={18} fill="#F1F5F9" stroke="#64748B" strokeWidth={1.5} />
          <rect x={x + 96} y={y + 37} width={16} height={4} fill="#24586D" />
          <rect x={x + 78} y={y + 54} width={52} height={18} fill="#F1F5F9" stroke="#64748B" strokeWidth={1.5} />
          <rect x={x + 96} y={y + 61} width={16} height={4} fill="#475569" />
          <rect x={x + 20} y={y + 60} width={36} height={18} rx={3} fill="#334155" />
          <rect x={x + 25} y={y + 57} width={26} height={6} rx={2} fill="#475569" />
        </g>
      )
      break
    case 'field_ops':
      furniture = (
        <g aria-hidden="true">
          {/* Dispatch rug */}
          <rect x={x + 6} y={y + 24} width={w - 12} height={h - 32} rx={4} fill="#E6ECEA" stroke="#C1CFC9" strokeWidth={1} />
          {/* Field visit schedule calendar board */}
          <rect x={x + 14} y={y + 28} width={64} height={52} fill="#FFFFFF" stroke="#334155" strokeWidth={2} />
          <rect x={x + 14} y={y + 28} width={64} height={11} fill="#24586D" />
          {[0, 1, 2].map((col) =>
            [0, 1].map((row) => (
              <rect
                key={`cal-${col}-${row}`}
                x={x + 20 + col * 18}
                y={y + 45 + row * 14}
                width={13}
                height={10}
                rx={1}
                fill={col === 1 && row === 0 ? '#2E7D5B' : col === 2 && row === 1 ? '#D97706' : '#E2E8F0'}
              />
            )),
          )}
          {/* Dispatch clipboard & hard-hat accent */}
          <rect x={x + 88} y={y + 38} width={48} height={40} fill="#C8A98A" stroke="#785A3C" strokeWidth={1.5} />
          <rect x={x + 94} y={y + 32} width={36} height={42} fill="#FFFFFF" stroke="#475569" strokeWidth={1.5} />
          <rect x={x + 104} y={y + 28} width={16} height={6} rx={1} fill="#334155" />
          <rect x={x + 100} y={y + 41} width={24} height={3} fill="#24586D" />
          <rect x={x + 100} y={y + 49} width={18} height={3} fill="#2E7D5B" />
          <rect x={x + 100} y={y + 57} width={22} height={3} fill="#94A3B8" />
          <rect x={x + 100} y={y + 64} width={12} height={3} fill="#D97706" />
        </g>
      )
      break
    case 'queue':
      furniture = (
        <g aria-hidden="true">
          <rect x={x + 16} y={y + 30} width={w - 32} height={66} fill="#F8FAFC" stroke="#334155" strokeWidth={2.5} />
          <rect x={x + 22} y={y + 36} width={46} height={10} fill="#E2E8F0" />
          <rect x={x + 71} y={y + 36} width={46} height={10} fill="#FEF3C7" />
          <rect x={x + 120} y={y + 36} width={46} height={10} fill="#D1FAE5" />
          <rect x={x + 24} y={y + 51} width={42} height={12} rx={1} fill="#24586D" />
          <rect x={x + 24} y={y + 67} width={42} height={12} rx={1} fill="#64748B" />
          <rect x={x + 73} y={y + 51} width={42} height={12} rx={1} fill="#D97706" />
          <rect x={x + 122} y={y + 51} width={42} height={12} rx={1} fill="#2E7D5B" />
          <circle cx={x + w - 26} cy={y + 20} r={8} fill="#FFFFFF" stroke="#334155" strokeWidth={1.5} />
          <line x1={x + w - 26} y1={y + 20} x2={x + w - 26} y2={y + 15} stroke="#24586D" strokeWidth={1.5} />
          <line x1={x + w - 26} y1={y + 20} x2={x + w - 22} y2={y + 20} stroke="#334155" strokeWidth={1.5} />
        </g>
      )
      break
    case 'comms': {
      const gmailCap = summary?.capabilities.find((c) => c.capability_id === 'comms.gmail.email')
      const metaWaCap = summary?.capabilities.find(
        (c) => c.capability_id === 'comms.whatsapp.meta_cloud',
      )
      const twilioWaCap = summary?.capabilities.find(
        (c) => c.capability_id === 'comms.whatsapp.read',
      )
      const activeWaCap = metaWaCap ?? twilioWaCap
      const voiceCap = summary?.capabilities.find(
        (c) => c.capability_id === 'comms.voice.fallback',
      )
      const gmailAvail = gmailCap?.availability ?? 'not_configured'
      const waAvail = activeWaCap?.availability ?? 'not_available'
      const voiceAvail = voiceCap?.availability ?? 'not_configured'
      const waLabel = activeWaCap?.provider === 'meta_cloud' ? 'WA Cloud' : 'WA slot'
      const waStatusText =
        waAvail === 'ready'
          ? 'Live'
          : waAvail === 'degraded'
            ? 'Standby'
            : waAvail === 'not_configured'
              ? 'Off'
              : 'Plug-in'
      const waScreenFill =
        waAvail === 'ready' ? '#DCFCE7' : waAvail === 'degraded' ? '#E2E8F0' : '#1E293B'
      const waScreenInk =
        waAvail === 'ready' ? '#166534' : waAvail === 'degraded' ? '#334155' : '#94A3B8'
      const gmailScreenFill =
        gmailAvail === 'ready' ? '#E0F2FE' : gmailAvail === 'degraded' ? '#E2E8F0' : '#334155'
      const gmailLineStroke = gmailAvail === 'ready' ? '#24586D' : '#CBD5E1'

      furniture = (
        <g aria-hidden="true">
          <rect x={x + 14} y={y + 60} width={w - 28} height={34} fill="#CBD5E1" stroke="#334155" strokeWidth={2} />
          <rect x={x + 14} y={y + 56} width={w - 28} height={8} fill="#C8A98A" stroke="#785A3C" strokeWidth={1.2} />
          {/* Gmail monitor (state-driven) */}
          <rect x={x + 22} y={y + 28} width={64} height={36} fill="#1E293B" stroke="#0F172A" strokeWidth={2} />
          <rect x={x + 26} y={y + 32} width={56} height={28} fill={gmailScreenFill} />
          <path d={`M ${x + 30} ${y + 36} L ${x + 54} ${y + 50} L ${x + 78} ${y + 36}`} fill="none" stroke={gmailLineStroke} strokeWidth={2} />
          <text x={x + 54} y={y + 82} textAnchor="middle" fontSize={8.5} fill="#0F172A" fontFamily="monospace">
            Gmail
          </text>
          {/* WhatsApp monitor (Meta Cloud / Twilio state-driven) */}
          <rect
            x={x + 98}
            y={y + 28}
            width={68}
            height={36}
            fill="#334155"
            stroke={waAvail === 'ready' ? '#166534' : '#64748B'}
            strokeWidth={2}
            strokeDasharray={waAvail === 'not_available' ? '4 2' : undefined}
          />
          <rect x={x + 102} y={y + 32} width={60} height={28} fill={waScreenFill} />
          <text x={x + 132} y={y + 49} textAnchor="middle" fontSize={8} fontWeight={600} fill={waScreenInk} fontFamily="monospace">
            {waLabel}
          </text>
          <text x={x + 132} y={y + 82} textAnchor="middle" fontSize={8.5} fill={waAvail === 'ready' ? '#166534' : '#64748B'} fontFamily="monospace">
            {waStatusText}
          </text>
          {/* Voice fallback handset status chip */}
          <circle cx={x + w - 18} cy={y + 16} r={5} fill={availabilityDotColor(voiceAvail)} stroke="#FFFFFF" strokeWidth={1.2} />
        </g>
      )
      break
    }
    case 'feedback':
      furniture = (
        <g aria-hidden="true">
          {/* Citizen verification service counter */}
          <rect x={x + 16} y={y + 46} width={w - 32} height={42} fill="#D8E2E7" stroke="#334155" strokeWidth={2} />
          <rect x={x + 16} y={y + 42} width={w - 32} height={8} fill="#C8A98A" stroke="#785A3C" strokeWidth={1.2} />
          {/* Clipboard form */}
          <rect x={x + 30} y={y + 56} width={44} height={26} fill="#FFFFFF" stroke="#475569" strokeWidth={1.5} />
          <rect x={x + 36} y={y + 62} width={28} height={3.5} fill="#2E7D5B" />
          <rect x={x + 36} y={y + 70} width={22} height={3.5} fill="#94A3B8" />
          {/* Verified badge sign */}
          <rect x={x + 94} y={y + 32} width={44} height={36} rx={3} fill="#ECFDF5" stroke="#2E7D5B" strokeWidth={1.5} />
          <path d={`M ${x + 105} ${y + 50} L ${x + 112} ${y + 57} L ${x + 126} ${y + 43}`} fill="none" stroke="#2E7D5B" strokeWidth={2.5} />
        </g>
      )
      break
    case 'officer_review':
      furniture = (
        <g aria-hidden="true">
          {/* Executive wooden review desk */}
          <rect x={x + 14} y={y + 46} width={w - 28} height={42} fill="#8C6D46" stroke="#4A3721" strokeWidth={2} />
          <rect x={x + 24} y={y + 54} width={48} height={28} fill="#FFFFFF" stroke="#475569" strokeWidth={1.5} />
          <rect x={x + 30} y={y + 60} width={36} height={3} fill="#334155" />
          <rect x={x + 30} y={y + 67} width={24} height={3} fill="#64748B" />
          <rect x={x + 30} y={y + 74} width={30} height={3} fill="#24586D" />
          {/* Brass approval seal stamp */}
          <rect x={x + 92} y={y + 34} width={28} height={10} rx={2} fill="#24586D" />
          <rect x={x + 102} y={y + 44} width={8} height={16} fill="#1E293B" />
          <rect x={x + 88} y={y + 60} width={36} height={12} rx={2} fill="#D97706" stroke="#92400E" strokeWidth={1} />
        </g>
      )
      break
    case 'avatar':
      furniture = (
        <g aria-hidden="true">
          {/* Central sleek AI Employee Hub Desk */}
          <rect x={x + 14} y={y + 22} width={w - 28} height={34} rx={3} fill="#E2E8F0" stroke="#334155" strokeWidth={2} />
          <rect x={cx - 22} y={y + 26} width={44} height={18} rx={2} fill="#1E293B" />
          <rect x={cx - 18} y={y + 29} width={36} height={12} fill="#CFE8EF" />
          <rect x={cx - 12} y={y + 33} width={16} height={2.5} fill="#24586D" />
          {/* Quiet coffee mug */}
          <rect x={x + w - 34} y={y + 30} width={10} height={12} rx={1} fill="#FFFFFF" stroke="#475569" strokeWidth={1.2} />
          <rect x={x + w - 24} y={y + 33} width={4} height={6} fill="none" stroke="#475569" strokeWidth={1.2} />
        </g>
      )
      break
  }

  return (
    <g>
      {selectionHalo}
      {furniture}
    </g>
  )
}

export const PixelOfficeCanvas: React.FC<PixelOfficeCanvasProps> = ({
  departmentCode,
  employee,
  stations,
  selectedStationId,
  onSelectStation,
  animatedStationId = null,
  animatedActivityLabel = null,
  animatedCaseRef = null,
  animatedIsWorking = false,
  isReplayMode = false,
  catchupQueueCount = 0,
  activeWaitSummary = null,
  replayToolbar = null,
}) => {
  const summaryMap = new Map<StationId, LiveOfficeStationSummary>()
  for (const s of stations) summaryMap.set(s.station_id, s)

  const hasRealActiveTask =
    employee.active_tasks.length > 0 &&
    (employee.worker_freshness === 'active' || employee.worker_freshness === 'stale')

  const targetStation: StationId = animatedStationId
    ? animatedStationId
    : hasRealActiveTask
      ? employee.current_station_id
      : 'avatar'

  const isActivelyWorking = Boolean(animatedIsWorking || hasRealActiveTask)
  const pose = workPoseForStation(targetStation, isActivelyWorking)

  const displayLabel = animatedActivityLabel
    ? isReplayMode
      ? `Replay: ${animatedActivityLabel}`
      : animatedActivityLabel
    : hasRealActiveTask
      ? employee.current_activity_label
      : employee.status === 'unconfigured'
        ? 'Unconfigured'
        : employee.worker_freshness === 'unknown'
          ? 'Health unknown · No active job'
          : employee.worker_freshness === 'offline'
            ? 'Offline'
            : employee.worker_freshness === 'stale'
              ? 'Stale heartbeat'
              : 'No active job'

  const displayCaseRef = animatedCaseRef ?? (hasRealActiveTask ? employee.current_tracking_ref : null)

  // Real corridor-waypoint walking animation (respects prefers-reduced-motion).
  const initialLayout = getStationLayout(targetStation)
  const [avatarPos, setAvatarPos] = useState<OfficePoint>({
    x: initialLayout.avatarX,
    y: initialLayout.avatarY,
  })
  const [isWalking, setIsWalking] = useState(false)
  const [walkPhase, setWalkPhase] = useState(0)
  const lastStationRef = useRef<StationId>(targetStation)
  const animFrameRef = useRef<number | null>(null)

  useEffect(() => {
    const prevStation = lastStationRef.current
    const dest = getStationLayout(targetStation)
    lastStationRef.current = targetStation

    const reducedMotion =
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches

    if (animFrameRef.current !== null) {
      cancelAnimationFrame(animFrameRef.current)
      animFrameRef.current = null
    }

    if (reducedMotion || prevStation === targetStation) {
      setAvatarPos({ x: dest.avatarX, y: dest.avatarY })
      setIsWalking(false)
      return
    }

    const waypoints = computeWalkPath(prevStation, targetStation)
    const startPt = getStationLayout(prevStation)
    const fullPath: OfficePoint[] = [{ x: startPt.avatarX, y: startPt.avatarY }, ...waypoints]

    let totalLen = 0
    const segLens: number[] = []
    for (let i = 1; i < fullPath.length; i++) {
      const len = Math.hypot(fullPath[i].x - fullPath[i - 1].x, fullPath[i].y - fullPath[i - 1].y)
      segLens.push(len)
      totalLen += len
    }

    if (totalLen < 2) {
      setAvatarPos({ x: dest.avatarX, y: dest.avatarY })
      setIsWalking(false)
      return
    }

    const durationMs = Math.min(900, Math.max(320, Math.round(totalLen * 1.45)))
    const startTime = performance.now()
    setIsWalking(true)

    const tick = (now: number) => {
      const elapsed = now - startTime
      const t = Math.min(1, elapsed / durationMs)
      const dist = t * totalLen
      let acc = 0
      for (let i = 0; i < segLens.length; i++) {
        if (acc + segLens[i] >= dist || i === segLens.length - 1) {
          const localT = segLens[i] > 0 ? Math.min(1, (dist - acc) / segLens[i]) : 1
          const p0 = fullPath[i]
          const p1 = fullPath[i + 1]
          setAvatarPos({
            x: p0.x + (p1.x - p0.x) * localT,
            y: p0.y + (p1.y - p0.y) * localT,
          })
          break
        }
        acc += segLens[i]
      }
      setWalkPhase(Math.floor(elapsed / 110) % 2)
      if (t < 1) {
        animFrameRef.current = requestAnimationFrame(tick)
      } else {
        setIsWalking(false)
        animFrameRef.current = null
      }
    }
    animFrameRef.current = requestAnimationFrame(tick)

    return () => {
      if (animFrameRef.current !== null) {
        cancelAnimationFrame(animFrameRef.current)
        animFrameRef.current = null
      }
    }
  }, [targetStation])

  // Subtle working bob (zero CSS glow/neon; only crisp pixel indicator while genuinely active)
  const [workTick, setWorkTick] = useState(0)
  useEffect(() => {
    if (!isActivelyWorking || isWalking) return
    const timer = window.setInterval(() => setWorkTick((n) => (n + 1) % 2), 650)
    return () => window.clearInterval(timer)
  }, [isActivelyWorking, isWalking])

  const legOffset = isWalking ? (walkPhase === 0 ? 3 : -3) : 0
  const bubbleLabel = displayLabel.length > 26 ? `${displayLabel.slice(0, 25)}…` : displayLabel
  const shortEmpName =
    employee.employee_name.length > 22
      ? `${employee.employee_name.slice(0, 21)}…`
      : employee.employee_name

  return (
    <div className="overflow-hidden rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)]">
      {/* Top office header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2 text-xs">
        <div className="flex min-w-0 items-center gap-2">
          <span className="font-mono font-semibold text-[var(--ls-ink)]">{departmentCode}</span>
          <span className="text-[var(--ls-muted)]">·</span>
          <span className="truncate font-medium text-[var(--ls-ink)]">{employee.employee_name}</span>
          {employee.active_revision_number ? (
            <span className="font-mono text-[11px] text-[var(--ls-muted)]">
              v{employee.active_revision_number}
            </span>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {catchupQueueCount > 0 ? (
            <span className="rounded border border-sky-200 bg-sky-50 px-2 py-0.5 font-mono text-[10px] font-medium text-sky-900">
              Catching up: {catchupQueueCount} queued
            </span>
          ) : null}
          {isReplayMode ? (
            <span className="rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-[10.5px] font-medium text-amber-900">
              Historical replay (read-only)
            </span>
          ) : null}
          <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-[var(--ls-ink-secondary)]">
            <span
              className="inline-block h-2 w-2 rounded-full"
              style={{
                backgroundColor: isActivelyWorking
                  ? '#2E7D5B'
                  : employee.worker_freshness === 'stale'
                    ? '#C05621'
                    : employee.worker_freshness === 'offline'
                      ? '#B91C1C'
                      : '#64748B',
              }}
            />
            {displayLabel}
          </span>
        </div>
      </div>

      {/* Cohesive Pixel Agents–style floor plan */}
      <div className="bg-[#DCE3E7] p-1">
        <svg
          role="group"
          aria-label={`Interactive Live Office floor plan for ${departmentCode}`}
          viewBox={`0 0 ${OFFICE_VIEWBOX.width} ${OFFICE_VIEWBOX.height}`}
          className="block h-auto w-full select-none rounded-[4px]"
          style={{ imageRendering: 'pixelated' }}
        >
          <defs>
            <pattern id="ls-oak-floor" width="48" height="24" patternUnits="userSpaceOnUse">
              <rect width="48" height="24" fill="#E9E4DB" />
              <path d="M 0 12 L 48 12 M 24 0 L 24 12 M 0 12 L 0 24 M 48 12 L 48 24" fill="none" stroke="#DDD6C9" strokeWidth="1" />
            </pattern>
          </defs>

          {/* Outer architectural wall & baseboard */}
          <rect x="0" y="0" width={OFFICE_VIEWBOX.width} height={OFFICE_VIEWBOX.height} fill="#64748B" />
          <rect x="8" y="8" width={OFFICE_VIEWBOX.width - 16} height="22" fill="#CBD5E1" />
          {/* North daylight windows */}
          {[110, 310, 510, 710].map((wx) => (
            <g key={`win-${wx}`} aria-hidden="true">
              <rect x={wx} y={10} width={58} height={14} fill="#E0F2FE" stroke="#475569" strokeWidth={1.5} />
              <line x1={wx + 29} y1={10} x2={wx + 29} y2={24} stroke="#94A3B8" strokeWidth={1} />
            </g>
          ))}

          {/* Main office plank floor */}
          <rect x="14" y="30" width={OFFICE_VIEWBOX.width - 28} height={OFFICE_VIEWBOX.height - 44} fill="url(#ls-oak-floor)" />

          {/* Calm walkable corridor paths */}
          <rect x="28" y={CORRIDOR_NORTH_Y - 14} width={OFFICE_VIEWBOX.width - 56} height={28} rx="4" fill="#F4F1EC" opacity={0.85} />
          <rect x="28" y={CORRIDOR_SOUTH_Y - 14} width={OFFICE_VIEWBOX.width - 56} height={28} rx="4" fill="#F4F1EC" opacity={0.85} />
          <rect x="222" y={CORRIDOR_NORTH_Y - 14} width={24} height={CORRIDOR_SOUTH_Y - CORRIDOR_NORTH_Y + 28} fill="#F4F1EC" opacity={0.85} />
          <rect x="632" y={CORRIDOR_NORTH_Y - 14} width={24} height={CORRIDOR_SOUTH_Y - CORRIDOR_NORTH_Y + 28} fill="#F4F1EC" opacity={0.85} />
          {/* Subtle corridor guide ticks */}
          <line x1="60" y1={CORRIDOR_NORTH_Y} x2="800" y2={CORRIDOR_NORTH_Y} stroke="#D6CFC2" strokeWidth="1.5" strokeDasharray="5 7" />
          <line x1="60" y1={CORRIDOR_SOUTH_Y} x2="800" y2={CORRIDOR_SOUTH_Y} stroke="#D6CFC2" strokeWidth="1.5" strokeDasharray="5 7" />

          {/* Center AI Hub carpet */}
          <rect x="316" y="182" width="256" height="90" rx="8" fill="#D4E2E7" stroke="#ADC4CC" strokeWidth="1.5" />

          {/* Potted plants flanking the central corridor */}
          <g aria-hidden="true">
            <rect x="32" y="218" width="18" height="16" rx="2" fill="#8C6D46" stroke="#4A3721" strokeWidth="1.5" />
            <rect x="30" y="204" width="22" height="15" rx="3" fill="#4E7B6E" />
            <rect x="35" y="198" width="12" height="10" rx="2" fill="#2E7D5B" />
            <rect x="810" y="218" width="18" height="16" rx="2" fill="#8C6D46" stroke="#4A3721" strokeWidth="1.5" />
            <rect x="808" y="204" width="22" height="15" rx="3" fill="#4E7B6E" />
            <rect x="813" y="198" width="12" height="10" rx="2" fill="#2E7D5B" />
          </g>

          {/* Clickable Workstation Hotspots */}
          {OFFICE_STATION_LAYOUT.map((st) => {
            const sum = summaryMap.get(st.stationId)
            const isSelected = selectedStationId === st.stationId
            const isTarget = targetStation === st.stationId
            const avail = sum?.availability ?? 'ready'
            const archivedCount = sum?.archived_count ?? 0
            const countLabel = (() => {
              if (avail === 'not_configured') return 'not configured'
              if (st.stationId === 'queue') {
                const open = (sum?.queue_count ?? 0) + (sum?.waiting_count ?? 0)
                return archivedCount > 0 ? `${open} open · ${archivedCount} arch` : `${open} open`
              }
              if (st.stationId === 'officer_review') {
                return `${(sum?.queue_count ?? 0) + (sum?.waiting_count ?? 0)} review`
              }
              if (st.stationId === 'field_ops') {
                const open = (sum?.active_count ?? 0) + (sum?.queue_count ?? 0)
                return open > 0 ? `${open} active · ${sum?.history_count ?? 0}` : `${sum?.history_count ?? 0}`
              }
              if (st.stationId === 'comms') {
                const q = sum?.queue_count ?? 0
                return q > 0 ? `${sum?.history_count ?? 0} · ${q} queued` : `${sum?.history_count ?? 0}`
              }
              if (st.stationId === 'feedback') {
                const act = sum?.waiting_count ?? 0
                return act > 0 ? `${act} active` : `${sum?.history_count ?? 0}`
              }
              if (st.stationId === 'memory') return `${sum?.history_count ?? 0} · ${sum?.queue_count ?? 0} pend`
              return `${sum?.history_count ?? 0}`
            })()

            return (
              <g
                key={st.stationId}
                role="button"
                tabIndex={0}
                aria-label={`${sum?.label ?? st.shortLabel}: ${avail.replace('_', ' ')}. ${countLabel}.`}
                aria-pressed={isSelected}
                onClick={() => onSelectStation(st.stationId)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    onSelectStation(st.stationId)
                  }
                }}
                className="cursor-pointer outline-none focus-visible:[&>rect.ls-hit]:stroke-[#24586D]"
              >
                {/* Invisible full hit area */}
                <rect className="ls-hit" x={st.x} y={st.y} width={st.width} height={st.height} fill="transparent" stroke="transparent" strokeWidth={2} rx={6} />
                {renderStationScene(st.stationId, st.x, st.y, st.width, st.height, isSelected, isTarget, sum)}

                {/* Crisp floating label chip on top edge */}
                <rect
                  x={st.x + 6}
                  y={st.y + 4}
                  width={Math.min(st.width - 12, st.shortLabel.length * 6.5 + 24)}
                  height={16}
                  rx={3}
                  fill={isSelected ? '#24586D' : '#FFFFFF'}
                  stroke={isSelected ? '#24586D' : '#CBD5E1'}
                  strokeWidth={1}
                  opacity={0.96}
                />
                <circle cx={st.x + 14} cy={st.y + 12} r={3} fill={availabilityDotColor(avail)} />
                <text
                  x={st.x + 21}
                  y={st.y + 15}
                  fontSize={9.5}
                  fontWeight={600}
                  fill={isSelected ? '#FFFFFF' : '#0F172A'}
                  fontFamily="system-ui, -apple-system, sans-serif"
                >
                  {st.shortLabel}
                </text>

                {/* Compact numeric pill at bottom-right corner */}
                <rect
                  x={st.x + st.width - Math.max(24, countLabel.length * 5.6 + 10)}
                  y={st.y + st.height - 15}
                  width={Math.max(24, countLabel.length * 5.6 + 10)}
                  height={14}
                  rx={3}
                  fill="#0F172A"
                  opacity={0.78}
                />
                <text
                  x={st.x + st.width - Math.max(24, countLabel.length * 5.6 + 10) / 2}
                  y={st.y + st.height - 5}
                  textAnchor="middle"
                  fontSize={8.5}
                  fill="#F8FAFC"
                  fontFamily="ui-monospace, SFMono-Regular, monospace"
                >
                  {countLabel}
                </text>
              </g>
            )
          })}

          {/* Single Animated Walking Pixel Employee Avatar */}
          <g
            role="button"
            tabIndex={0}
            aria-label={`AI Employee ${employee.employee_name}: ${displayLabel}. Inspect employee desk.`}
            onClick={() => onSelectStation('avatar')}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault()
                onSelectStation('avatar')
              }
            }}
            className="cursor-pointer outline-none"
            style={{
              transform: `translate(${avatarPos.x}px, ${avatarPos.y}px)`,
            }}
          >
            {/* Ground shadow */}
            <ellipse cx={0} cy={15} rx={12} ry={4.5} fill="#0F172A" opacity={0.22} />

            {/* Walking pixel legs */}
            <rect x={-7} y={10 + (isWalking ? legOffset * 0.4 : 0)} width={5} height={6} fill="#1E293B" />
            <rect x={2} y={10 - (isWalking ? legOffset * 0.4 : 0)} width={5} height={6} fill="#1E293B" />

            {/* Pixel torso */}
            <rect
              x={-10}
              y={-5 + (isActivelyWorking && !isWalking ? (workTick === 0 ? 0 : -1) : 0)}
              width={20}
              height={16}
              rx={2}
              fill={isActivelyWorking ? '#24586D' : '#64748B'}
              stroke="#0F172A"
              strokeWidth={2}
            />
            {/* Tie / badge detail */}
            <rect x={-2} y={-2} width={4} height={8} fill="#F8FAFC" opacity={0.85} />

            {/* Work-pose prop beside avatar (only during genuine active/replay work) */}
            {!isWalking && pose === 'reading' ? (
              <rect x={11} y={-2} width={9} height={11} rx={1} fill="#FEF3C7" stroke="#92400E" strokeWidth={1.2} />
            ) : !isWalking && pose === 'presenting' ? (
              <rect x={11} y={-4} width={9} height={13} rx={1} fill="#FFFFFF" stroke="#24586D" strokeWidth={1.5} />
            ) : !isWalking && pose === 'typing' ? (
              <rect x={-14} y={2 + (workTick === 0 ? 0 : -2)} width={5} height={4} fill="#2E7D5B" />
            ) : null}

            {/* Pixel head */}
            <rect
              x={-10}
              y={-22 + (isActivelyWorking && !isWalking ? (workTick === 0 ? 0 : -1) : 0)}
              width={20}
              height={17}
              rx={2}
              fill="#F1F5F9"
              stroke="#0F172A"
              strokeWidth={2}
            />
            {/* Eyes */}
            <rect x={-6} y={-15} width={4} height={4} fill={isActivelyWorking ? '#24586D' : '#64748B'} />
            <rect x={2} y={-15} width={4} height={4} fill={isActivelyWorking ? '#24586D' : '#64748B'} />

            {/* Compact speech/activity tag above avatar when walking, working, or replaying */}
            {(isWalking || isActivelyWorking || isReplayMode) ? (
              <g transform="translate(0, -34)">
                <rect x={-68} y={-12} width={136} height={17} rx={4} fill="#0F172A" opacity={0.92} />
                <text
                  x={0}
                  y={-1}
                  textAnchor="middle"
                  fontSize={8.5}
                  fontWeight={500}
                  fill="#FFFFFF"
                  fontFamily="system-ui, -apple-system, sans-serif"
                >
                  {isWalking ? 'Walking…' : bubbleLabel}
                </text>
              </g>
            ) : null}
          </g>
        </svg>
      </div>

      {/* Visible Current-Task Panel inside the office frame */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-3.5 py-2 text-[11px]">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
          <span className="font-semibold text-[var(--ls-ink)]">{shortEmpName}</span>
          {displayCaseRef ? (
            <span className="rounded bg-[#E5F0F4] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[#24586D]">
              {displayCaseRef}
            </span>
          ) : null}
          <span className="text-[var(--ls-ink-secondary)]">
            {isWalking ? 'Moving to' : 'At'} <strong>{getStationLayout(targetStation).shortLabel}</strong> · {displayLabel}
          </span>
        </div>
        {activeWaitSummary ? (
          <span className="rounded border border-amber-200 bg-amber-50 px-2 py-0.5 font-mono text-[10px] text-amber-900">
            {activeWaitSummary}
          </span>
        ) : null}
      </div>

      {/* Docked Replay Playback Controls (side-by-side with the office — zero scrolling back and forth!) */}
      {replayToolbar ? (
        <div className="space-y-2 border-t border-amber-200 bg-amber-50/80 px-3.5 py-2.5 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-mono text-[10.5px] font-semibold text-[#24586D]">
                {replayToolbar.trackingRef}
              </span>
              {replayToolbar.isReplayMode ? (
                <>
                  <button
                    type="button"
                    onClick={replayToolbar.onPrev}
                    disabled={replayToolbar.stepIndex === 0}
                    className="rounded border border-[var(--ls-border-strong)] bg-white px-2 py-0.5 text-[11px] font-medium text-[var(--ls-ink)] disabled:opacity-40"
                  >
                    Previous
                  </button>
                  <button
                    type="button"
                    onClick={replayToolbar.onPlayPause}
                    className="rounded bg-[#24586D] px-2.5 py-0.5 text-[11px] font-medium text-white"
                  >
                    {replayToolbar.isPlaying ? 'Pause' : 'Play'}
                  </button>
                  <button
                    type="button"
                    onClick={replayToolbar.onNext}
                    disabled={replayToolbar.stepIndex >= replayToolbar.totalSteps - 1}
                    className="rounded border border-[var(--ls-border-strong)] bg-white px-2 py-0.5 text-[11px] font-medium text-[var(--ls-ink)] disabled:opacity-40"
                  >
                    Next
                  </button>
                </>
              ) : null}
            </div>
            <div className="flex items-center gap-2">
              {replayToolbar.isReplayMode ? (
                <>
                  <span className="font-mono text-[10.5px] text-amber-950 tabular-nums">
                    Step {replayToolbar.stepIndex + 1} / {replayToolbar.totalSteps}
                  </span>
                  <select
                    aria-label="Replay speed"
                    value={replayToolbar.speed}
                    onChange={(e) => replayToolbar.onSpeedChange(Number(e.target.value))}
                    className="rounded border border-amber-300 bg-white px-1.5 py-0.5 font-mono text-[10.5px]"
                  >
                    {[0.5, 1, 2].map((sp) => (
                      <option key={sp} value={sp}>
                        {sp}x
                      </option>
                    ))}
                  </select>
                </>
              ) : null}
              <button
                type="button"
                onClick={replayToolbar.onToggleReplay}
                disabled={replayToolbar.totalSteps === 0}
                className="rounded border border-[var(--ls-border-strong)] bg-white px-2.5 py-0.5 text-[11px] font-medium text-[var(--ls-ink)] disabled:opacity-40"
              >
                {replayToolbar.isReplayMode ? 'Exit replay' : `Replay ${replayToolbar.totalSteps} steps`}
              </button>
            </div>
          </div>
          {replayToolbar.isReplayMode ? (
            <>
              <input
                type="range"
                aria-label="Replay timeline position"
                min={0}
                max={Math.max(0, replayToolbar.totalSteps - 1)}
                value={replayToolbar.stepIndex}
                onChange={(e) => replayToolbar.onScrub(Number(e.target.value))}
                className="w-full accent-[#24586D]"
              />
              <div className="truncate text-[11px] text-amber-950">
                <strong className="font-medium">{replayToolbar.activeTitle}:</strong>{' '}
                {replayToolbar.activeSummary}
              </div>
            </>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
