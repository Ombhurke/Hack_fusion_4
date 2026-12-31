import React, { useId, useLayoutEffect, useRef, useState } from 'react'
import { softFill, VISUAL_COLORS } from './officerVisualTokens'

/** Small animated graphics for the officer screens. They only draw numbers the page already has. */

/** Counts to a new value once. Shows it at once when motion is reduced. */
export const CountUp: React.FC<{ value: number }> = ({ value }) => {
  const node = useRef<HTMLSpanElement>(null)
  const shown = useRef(0)
  useLayoutEffect(() => {
    const el = node.current
    const from = shown.current
    shown.current = value
    if (
      !el ||
      from === value ||
      typeof window.matchMedia !== 'function' ||
      window.matchMedia('(prefers-reduced-motion: reduce)').matches ||
      document.documentElement.dataset.reducedMotion === 'true'
    ) {
      return
    }
    const start = performance.now()
    let frame = 0
    const tick = (now: number) => {
      const p = Math.min(1, Math.max(0, (now - start) / 1000))
      el.textContent = String(Math.round(from + (value - from) * (1 - (1 - p) ** 4)))
      if (p < 1) frame = requestAnimationFrame(tick)
    }
    tick(start)
    return () => {
      cancelAnimationFrame(frame)
      el.textContent = String(value)
    }
  }, [value])
  return <span ref={node}>{value}</span>
}

/** One horizontal bar that grows from the left. `value` is read against `max`. */
export const GrowBar: React.FC<{
  value: number
  max: number
  color?: string
  className?: string
  track?: string
  /** Place in a list, so bars arrive one after another. */
  order?: number
}> = ({ value, max, color = VISUAL_COLORS.brand, className = 'h-2.5', track = 'bg-[var(--ls-surface-subtle)]', order = 0 }) => {
  const pct = max > 0 ? Math.min(100, Math.max(0, (value / max) * 100)) : 0
  return (
    <span aria-hidden="true" className={`block w-full overflow-hidden rounded-full ${track} ${className}`}>
      <span
        className="ls-grow-x block h-full rounded-full transition-[width] duration-700 ease-out"
        style={{ width: `${pct}%`, background: softFill(color), animationDelay: `${order * 70}ms` }}
      />
    </span>
  )
}

export interface VisualSlice {
  key: string
  label: string
  value: number
  color: string
}

const RING = { radius: 62, stroke: 13, gap: 6 }
const RING_LENGTH = 2 * Math.PI * RING.radius
/** Room for two round ends, so even one case stays visible. */
const MIN_ARC = RING.stroke + RING.gap + 2

/** A ring for parts that add up to a whole, with a legend that carries every value. */
export const SliceRing: React.FC<{ slices: VisualSlice[]; caption: string }> = ({ slices, caption }) => {
  const maskId = useId()
  const [activeKey, setActiveKey] = useState<string | null>(null)
  const visible = slices.filter((s) => s.value > 0)
  const total = visible.reduce((sum, s) => sum + s.value, 0)
  const active = visible.find((s) => s.key === activeKey)
  const spare = RING_LENGTH - visible.length * MIN_ARC
  const arcs = visible.map((s, i) => ({
    ...s,
    start: visible.slice(0, i).reduce((sum, p) => sum + MIN_ARC + (p.value / total) * spare, 0),
    size: MIN_ARC + (s.value / total) * spare,
  }))
  const inset = visible.length > 1 ? RING.stroke + RING.gap : 0

  return (
    <div className="flex flex-wrap items-center gap-x-8 gap-y-5">
      <div className="relative h-40 w-40 shrink-0">
        <svg viewBox="0 0 144 144" aria-hidden="true" className="h-full w-full -rotate-90 overflow-visible">
          <mask id={maskId} maskUnits="userSpaceOnUse" x="-8" y="-8" width="160" height="160">
            <circle
              cx="72" cy="72" r={RING.radius} fill="none" stroke="#fff" strokeWidth={RING.stroke + 8}
              strokeDasharray={RING_LENGTH} className="ls-ring-sweep"
              style={{ '--ls-ring': RING_LENGTH } as React.CSSProperties}
            />
          </mask>
          <circle cx="72" cy="72" r={RING.radius} fill="none" stroke="var(--ls-surface-subtle)" strokeWidth={RING.stroke} opacity={total ? 0.6 : 1} />
          <g mask={`url(#${maskId})`}>
            {arcs.map((a) => (
              <circle
                key={a.key} cx="72" cy="72" r={RING.radius} fill="none" stroke={a.color}
                strokeWidth={activeKey === a.key ? RING.stroke + 3 : RING.stroke}
                strokeLinecap={inset ? 'round' : 'butt'}
                strokeDasharray={`${a.size - inset} ${RING_LENGTH}`} strokeDashoffset={-(a.start + inset / 2)}
                opacity={active && active.key !== a.key ? 0.28 : 1}
                className="transition-[stroke-width,opacity] duration-300 ease-out"
                onPointerEnter={() => setActiveKey(a.key)}
                onPointerLeave={() => setActiveKey(null)}
              />
            ))}
          </g>
        </svg>
        <p className="pointer-events-none absolute inset-0 m-auto h-fit w-[98px] text-center text-xs font-medium leading-snug text-[var(--ls-muted)] first-line:text-[30px] first-line:font-semibold first-line:leading-tight first-line:text-[var(--ls-ink)] first-line:[font-family:var(--ls-font-serif)]">
          {active ? (
            <>
              <span className="block">{active.value}</span>
              <span className="block">{active.label}</span>
            </>
          ) : (
            caption
          )}
        </p>
      </div>
      <dl className="min-w-40 flex-1">
        {slices.map((s) => (
          <div
            key={s.key}
            onPointerEnter={() => setActiveKey(s.key)}
            onPointerLeave={() => setActiveKey(null)}
            className={`-mx-3 flex items-center justify-between gap-3 rounded-lg px-3 py-1.5 text-sm transition-[background-color,opacity] duration-300 ${
              activeKey === s.key ? 'bg-[var(--ls-surface-subtle)]' : active ? 'opacity-50' : ''
            }`}
          >
            <dt className="flex items-center gap-2.5 text-[var(--ls-ink-secondary)]">
              <span aria-hidden="true" className="h-2.5 w-2.5 rounded-full" style={{ background: s.color }} />
              {s.label}
            </dt>
            <dd className={`text-base font-semibold tabular-nums ${s.value ? 'text-[var(--ls-ink)]' : 'text-[var(--ls-muted)]'}`}>{s.value}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}

/** One bar split into stages, to show where the work sits. Values stay in the legend. */
export const SegmentBar: React.FC<{ segments: VisualSlice[] }> = ({ segments }) => {
  const [activeKey, setActiveKey] = useState<string | null>(null)
  const dim = (key: string) => (activeKey && activeKey !== key ? 'opacity-35' : '')
  return (
    <div>
      <div aria-hidden="true" className="ls-grow-x flex h-3.5 gap-1">
        {segments.filter((s) => s.value > 0).map((s) => (
          <span
            key={s.key}
            onPointerEnter={() => setActiveKey(s.key)}
            onPointerLeave={() => setActiveKey(null)}
            className={`h-full min-w-3.5 rounded-full transition-[flex-grow,opacity] duration-500 ease-out ${dim(s.key)}`}
            style={{ flexGrow: s.value, flexBasis: 0, background: s.color }}
          />
        ))}
      </div>
      <dl className="mt-3.5 flex flex-wrap gap-x-8 gap-y-2">
        {segments.map((s) => (
          <div
            key={s.key}
            onPointerEnter={() => setActiveKey(s.key)}
            onPointerLeave={() => setActiveKey(null)}
            className={`flex items-baseline gap-2.5 text-sm transition-opacity duration-300 ${dim(s.key)}`}
          >
            <dt className="flex items-center gap-2.5 text-[var(--ls-ink-secondary)]">
              <span aria-hidden="true" className="h-2.5 w-2.5 rounded-full" style={{ background: s.color }} />
              {s.label}
            </dt>
            <dd className={`text-base font-semibold tabular-nums ${s.value ? 'text-[var(--ls-ink)]' : 'text-[var(--ls-muted)]'}`}>{s.value}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}

export interface Figure {
  label: string
  value: number
  /** Colour used only when the value is above zero. */
  alert?: 'late' | 'soon'
}

/** A row of plain numbers without a card around each one. Zero stays quiet. */
export const FigureRow: React.FC<{ figures: Figure[]; className?: string }> = ({ figures, className = '' }) => (
  <dl className={`flex flex-wrap gap-x-8 gap-y-3 ${className}`}>
    {figures.map((f) => (
      <div key={f.label} className="flex flex-col-reverse">
        <dt className="mt-0.5 text-xs text-[var(--ls-muted)]">{f.label}</dt>
        <dd
          className={`ls-serif text-[26px] font-semibold leading-tight tabular-nums lining-nums ${
            !f.value
              ? 'text-[var(--ls-muted)]'
              : f.alert === 'late'
                ? 'text-[var(--ls-state-danger-fg)]'
                : f.alert === 'soon'
                  ? 'text-[var(--ls-state-warning-fg)]'
                  : 'text-[var(--ls-ink)]'
          }`}
        >
          <CountUp value={f.value} />
        </dd>
      </div>
    ))}
  </dl>
)

/** Short steps that fill up to the current one. Always shown beside its text label. */
export const StepTrack: React.FC<{ step: number; steps?: number; color?: string }> = ({ step, steps = 5, color = VISUAL_COLORS.brand }) => (
  <span aria-hidden="true" className="flex w-24 gap-1">
    {Array.from({ length: steps }, (_, i) => (
      <span key={i} className="h-1.5 flex-1 overflow-hidden rounded-full bg-[var(--ls-selected)]/70">
        {i < step ? <span className="ls-grow-x block h-full rounded-full" style={{ background: color, animationDelay: `${i * 110}ms`, animationDuration: '600ms' }} /> : null}
      </span>
    ))}
  </span>
)

/** Time left before a deadline, drawn against three days. Shorter and warmer means more urgent. */
export const TimeLeftBar: React.FC<{ hours: number }> = ({ hours }) => (
  <GrowBar
    value={hours <= 0 ? 72 : Math.max(3, hours)}
    max={72}
    color={hours <= 0 ? VISUAL_COLORS.late : hours <= 24 ? VISUAL_COLORS.soon : VISUAL_COLORS.good}
    className="h-1.5 max-w-24"
    track="bg-[var(--ls-selected)]/60"
  />
)
