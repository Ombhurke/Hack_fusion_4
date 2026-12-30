'use client'
import React, { useState } from 'react'

interface GovernancePillar {
  id: string
  index: string
  title: string
  desc: string
  control: string
  gateStage: 'signal' | 'policy' | 'officer' | 'audit'
}

const PILLARS: GovernancePillar[] = [
  {
    id: 'transparent',
    index: '01',
    title: 'Transparent tracking',
    desc: 'Every grievance receives a unique LS- tracking reference and a chronological activity timeline tied to real backend records.',
    control: 'Public reference lookup + citizen receipt PDF',
    gateStage: 'audit',
  },
  {
    id: 'accountable',
    index: '02',
    title: 'Accountable coordination',
    desc: 'Clear department ownership, work-order assignment events, and SLA targets replace opaque hand-offs across teams.',
    control: 'Category Master rules + jurisdictional RBAC',
    gateStage: 'policy',
  },
  {
    id: 'evidence',
    index: '03',
    title: 'Evidence-based closure',
    desc: 'Completion photographs and inspection notes are attached to the case; no grievance closes merely because a photo was uploaded.',
    control: 'Verified proof + citizen dispute & reopen rights',
    gateStage: 'officer',
  },
  {
    id: 'notifications',
    index: '04',
    title: 'Citizen notifications',
    desc: 'Direct department message threads and status updates keep citizens informed at every transition.',
    control: 'Portal timeline + structured event history',
    gateStage: 'signal',
  },
  {
    id: 'human',
    index: '05',
    title: 'Human-supervised decisions',
    desc: 'AI assists with understanding, classification, and recommendations — authorized human officers govern restricted and sensitive actions.',
    control: 'Mandatory human approval gate',
    gateStage: 'officer',
  },
]

const GATES: Array<{ id: GovernancePillar['gateStage']; label: string; sub: string }> = [
  { id: 'signal', label: 'AI Signal', sub: 'Model-assisted intake & summary' },
  { id: 'policy', label: 'Policy Gate', sub: 'Deterministic category & sensitivity rules' },
  { id: 'officer', label: 'Officer Approval', sub: 'Authorized human decision & override' },
  { id: 'audit', label: 'Immutable Audit', sub: 'Timestamped record & citizen receipt' },
]

export const TrustGovernanceShowcase: React.FC = () => {
  const [activeId, setActiveId] = useState<string>('human')
  const active = PILLARS.find((p) => p.id === activeId) || PILLARS[4]

  return (
    <div className="grid grid-cols-1 items-start gap-10 lg:grid-cols-12 lg:gap-12">
      {/* Left: Editorial headline + Layered 3D Governance Stack Visual */}
      <div className="space-y-6 lg:col-span-5">
        <div className="space-y-3">
          <p className="text-[11px] font-semibold uppercase tracking-widest text-[var(--ls-brand)]">
            Trust & Governance
          </p>
          <h2 className="ls-serif text-3xl font-semibold tracking-tight text-[var(--ls-ink)] sm:text-4xl">
            Intelligence is not Authority.
          </h2>
          <p className="text-sm leading-relaxed text-[var(--ls-ink-secondary)]">
            LokSuno separates AI assistance from administrative power. Every sensitive case,
            restricted action, and final closure stays under deterministic policy and accountable
            human review.
          </p>
        </div>

        {/* Layered depth governance diagram (not a card grid) */}
        <div className="relative pt-4">
          <div
            aria-hidden="true"
            className="absolute inset-x-4 bottom-0 top-10 rounded-3xl border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] opacity-75"
          />
          <div className="relative space-y-2.5 rounded-3xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 shadow-[0_24px_55px_-28px_rgba(18,38,58,0.28)]">
            <div className="flex items-center justify-between border-b border-[var(--ls-divider)] pb-3">
              <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-[var(--ls-brand)]">
                Decision Authority Layer
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-[var(--ls-state-success-bg)] px-2.5 py-0.5 text-[10px] font-semibold text-[var(--ls-state-success-fg)]">
                <span className="h-1.5 w-1.5 rounded-full bg-[var(--ls-state-success-fg)]" />
                Enforced
              </span>
            </div>

            {GATES.map((gate, i) => {
              const highlighted = gate.id === active.gateStage
              return (
                <div
                  key={gate.id}
                  className={`flex items-center justify-between gap-3 rounded-2xl border px-3.5 py-2.5 transition-all duration-300 ${
                    highlighted
                      ? 'translate-x-1.5 border-[var(--ls-brand)] bg-[var(--ls-surface-subtle)] shadow-xs'
                      : 'border-transparent bg-[var(--ls-canvas)]/60 opacity-80'
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <span
                      className={`inline-flex h-6 w-6 items-center justify-center rounded-lg font-mono text-[10px] font-bold ${
                        highlighted
                          ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                          : 'border border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-muted)]'
                      }`}
                    >
                      {i + 1}
                    </span>
                    <div>
                      <p className="text-xs font-semibold text-[var(--ls-ink)]">{gate.label}</p>
                      <p className="text-[11px] text-[var(--ls-muted)]">{gate.sub}</p>
                    </div>
                  </div>
                  {highlighted ? (
                    <span className="h-2 w-2 rounded-full bg-[var(--ls-brand)]" aria-hidden="true" />
                  ) : null}
                </div>
              )
            })}
          </div>
        </div>
      </div>

      {/* Right: Interactive Editorial Ruled Index (distinct from card grids) */}
      <div className="divide-y divide-[var(--ls-divider)] border-y border-[var(--ls-divider)] lg:col-span-7">
        {PILLARS.map((pillar) => {
          const isOpen = pillar.id === activeId
          return (
            <button
              key={pillar.id}
              type="button"
              onClick={() => setActiveId(pillar.id)}
              onMouseEnter={() => setActiveId(pillar.id)}
              aria-expanded={isOpen}
              className={`group flex w-full items-start gap-5 px-2 py-5 text-left transition-colors sm:px-4 ${
                isOpen ? 'bg-[var(--ls-surface-subtle)]/55' : 'hover:bg-[var(--ls-surface-subtle)]/30'
              }`}
            >
              <span
                className={`mt-0.5 font-mono text-xs font-bold transition-colors ${
                  isOpen ? 'text-[var(--ls-brand)]' : 'text-[var(--ls-muted)]'
                }`}
              >
                {pillar.index}
              </span>
              <div className="min-w-0 flex-1 space-y-1.5">
                <div className="flex items-center justify-between gap-3">
                  <h3
                    className={`text-base font-semibold transition-colors sm:text-lg ${
                      isOpen ? 'text-[var(--ls-brand)]' : 'text-[var(--ls-ink)]'
                    }`}
                  >
                    {pillar.title}
                  </h3>
                  <span
                    aria-hidden="true"
                    className={`inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-xs transition ${
                      isOpen
                        ? 'rotate-90 border-[var(--ls-brand)] bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                        : 'border-[var(--ls-divider)] text-[var(--ls-muted)]'
                    }`}
                  >
                    →
                  </span>
                </div>
                <p className="text-sm leading-relaxed text-[var(--ls-ink-secondary)]">
                  {pillar.desc}
                </p>
                {isOpen ? (
                  <p className="pt-1 font-mono text-[11px] font-semibold text-[var(--ls-brand)]">
                    Safeguard: {pillar.control}
                  </p>
                ) : null}
              </div>
            </button>
          )
        })}
      </div>
    </div>
  )
}
