'use client'
import React, { useRef, useState } from 'react'

/**
 * Interactive CSS 3D + Vector Civic Ecosystem visual.
 * Lightweight, zero WebGL overhead, Alice Blue palette, respects reduced motion.
 */
export const CivicEcosystem3D: React.FC = () => {
  const stageRef = useRef<HTMLDivElement | null>(null)
  const [tilt, setTilt] = useState({ rx: 0, ry: 0 })

  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    const el = stageRef.current
    if (!el) return
    if (
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    ) {
      return
    }
    const rect = el.getBoundingClientRect()
    const px = (e.clientX - rect.left) / rect.width - 0.5
    const py = (e.clientY - rect.top) / rect.height - 0.5
    setTilt({
      rx: Math.max(-6, Math.min(6, -py * 10)),
      ry: Math.max(-7, Math.min(7, px * 12)),
    })
  }

  const handleMouseLeave = () => {
    setTilt({ rx: 0, ry: 0 })
  }

  return (
    <div
      ref={stageRef}
      onMouseMove={handleMouseMove}
      onMouseLeave={handleMouseLeave}
      aria-label="Interactive civic infrastructure ecosystem illustration"
      className="ls-3d-stage relative mx-auto w-full max-w-[490px] select-none"
    >
      <div
        className="ls-3d-card relative overflow-hidden rounded-3xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 shadow-[0_24px_60px_-24px_rgba(18,38,58,0.22)] sm:p-6"
        style={{
          transform: `rotateX(${tilt.rx}deg) rotateY(${tilt.ry}deg)`,
        }}
      >
        {/* Subtle blueprint grid inside diorama */}
        <div className="ls-grid-bg pointer-events-none absolute inset-0 opacity-80" aria-hidden="true" />

        {/* Soft radial aura behind building */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute left-1/2 top-1/2 h-56 w-56 -translate-x-1/2 -translate-y-1/2 rounded-full bg-[var(--ls-surface-subtle)] opacity-90"
        />

        {/* Floating top-left pin: Water Supply */}
        <div
          className="ls-float-1 relative z-10 inline-flex items-center gap-1.5 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)] shadow-xs"
          style={{ transform: 'translateZ(26px)' }}
        >
          <span className="h-2 w-2 rounded-full bg-[var(--ls-brand)]" />
          <span>Water & Pipelines</span>
        </div>

        {/* Main crisp civic building SVG */}
        <div className="relative z-0 -mt-2 flex items-center justify-center">
          <svg
            viewBox="0 0 420 260"
            className="h-auto w-full max-w-[410px]"
            fill="none"
            aria-hidden="true"
          >
            {/* Isometric ground platform */}
            <ellipse cx="210" cy="212" rx="168" ry="30" fill="#E4F0FB" stroke="#CDE0F2" strokeWidth="1.5" />

            {/* Roads & infrastructure lines */}
            <path d="M52 212 Q140 198 210 212 T368 212" stroke="#7FA2C2" strokeWidth="2.5" strokeLinecap="round" />
            <path d="M98 188 Q160 156 210 158" className="ls-dash-anim" stroke="#1D5B79" strokeWidth="1.6" />
            <path d="M322 184 Q260 156 210 158" className="ls-dash-anim" stroke="#1D5B79" strokeWidth="1.6" />

            {/* Left & right trees */}
            <g>
              <line x1="88" y1="205" x2="88" y2="178" stroke="#526F8C" strokeWidth="2" />
              <circle cx="88" cy="166" r="18" fill="#E4F0FB" stroke="#1D5B79" strokeWidth="1.5" />
              <line x1="332" y1="205" x2="332" y2="178" stroke="#526F8C" strokeWidth="2" />
              <circle cx="332" cy="166" r="18" fill="#E4F0FB" stroke="#1D5B79" strokeWidth="1.5" />
            </g>

            {/* Streetlights */}
            <g stroke="#2E4A66" strokeWidth="1.6" strokeLinecap="round">
              <path d="M126 208 V158 H134" />
              <circle cx="134" cy="161" r="3" fill="#FFF3DC" stroke="#8A5415" strokeWidth="1.2" />
              <path d="M294 208 V158 H286" />
              <circle cx="286" cy="161" r="3" fill="#FFF3DC" stroke="#8A5415" strokeWidth="1.2" />
            </g>

            {/* Municipal / Civic Hall (Indian classical-modern silhouette) */}
            <g>
              {/* Base plinth */}
              <rect x="138" y="198" width="144" height="10" rx="2" fill="#CDE1F4" stroke="#1D5B79" strokeWidth="1.4" />
              {/* Main wing */}
              <rect x="148" y="116" width="124" height="82" rx="3" fill="#F7FBFF" stroke="#1D5B79" strokeWidth="1.8" />
              {/* Columns */}
              <rect x="164" y="128" width="8" height="70" fill="#E4F0FB" stroke="#7FA2C2" strokeWidth="1" />
              <rect x="188" y="128" width="8" height="70" fill="#E4F0FB" stroke="#7FA2C2" strokeWidth="1" />
              <rect x="224" y="128" width="8" height="70" fill="#E4F0FB" stroke="#7FA2C2" strokeWidth="1" />
              <rect x="248" y="128" width="8" height="70" fill="#E4F0FB" stroke="#7FA2C2" strokeWidth="1" />
              {/* Central entrance arch */}
              <path d="M198 198 V162 A12 12 0 0 1 222 162 V198 Z" fill="#1D5B79" />
              {/* Roof cornice */}
              <rect x="140" y="108" width="140" height="10" rx="2" fill="#E4F0FB" stroke="#1D5B79" strokeWidth="1.6" />
              {/* Dome (modern Indian civic identity) */}
              <path d="M174 108 A36 34 0 0 1 246 108 Z" fill="#F0F8FF" stroke="#1D5B79" strokeWidth="1.8" />
              {/* Spire & flag */}
              <line x1="210" y1="74" x2="210" y2="48" stroke="#1D5B79" strokeWidth="2" strokeLinecap="round" />
              <circle cx="210" cy="46" r="4" fill="#1D5B79" />
            </g>

            {/* Verified resolution badge */}
            <g transform="translate(260, 82)">
              <circle cx="0" cy="0" r="16" fill="#1D5B79" />
              <path d="M-6 0.5 L-2 4.5 L6.5 -4.5" stroke="#F0F8FF" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
            </g>

            {/* Active tracking pin */}
            <g transform="translate(154, 92)">
              <circle cx="0" cy="0" r="12" fill="#E8F4EC" stroke="#206444" strokeWidth="1.5" />
              <circle cx="0" cy="0" r="4" fill="#206444" />
            </g>
          </svg>
        </div>

        {/* Bottom floating status chips */}
        <div
          className="relative z-10 mt-1 flex flex-wrap items-center justify-between gap-2"
          style={{ transform: 'translateZ(20px)' }}
        >
          <div className="ls-float-2 inline-flex items-center gap-1.5 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)] shadow-xs">
            <span className="h-2 w-2 rounded-full bg-[#206444]" />
            <span>Evidence Verified</span>
          </div>
          <div className="ls-float-3 inline-flex items-center gap-1.5 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink-secondary)] shadow-xs">
            <span className="font-mono text-[10px] font-semibold text-[var(--ls-brand)]">LS-2026</span>
            <span>Live Tracking</span>
          </div>
        </div>
      </div>
    </div>
  )
}
