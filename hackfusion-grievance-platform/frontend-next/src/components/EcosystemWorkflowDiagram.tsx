'use client'
import React, { useState } from 'react'

interface WorkflowNode {
  id: string
  step: string
  label: string
  shortRole: string
  detail: string
  accent: string
  icon: React.ReactNode
}

const WORKFLOW_NODES: WorkflowNode[] = [
  {
    id: 'citizen',
    step: '01',
    label: 'Citizen',
    shortRole: 'Intake',
    detail:
      'Reports a civic issue in English, Hindi, or Marathi via guided chat or structured form with optional photo/GPS.',
    accent: 'var(--ls-brand)',
    icon: (
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
        <circle cx="12" cy="8" r="4" />
        <path d="M4 20c0-4 3.6-6.5 8-6.5s8 2.5 8 6.5" strokeLinecap="round" />
      </svg>
    ),
  },
  {
    id: 'sahayak',
    step: '02',
    label: 'Sahayak AI',
    shortRole: 'Structuring',
    detail:
      'Guides missing fields one step at a time, classifies intent, and prepares a reviewable draft — never auto-submits.',
    accent: 'var(--ls-state-info-fg)',
    icon: (
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
        <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3Z" strokeLinejoin="round" />
        <path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8L19 16Z" strokeLinejoin="round" />
      </svg>
    ),
  },
  {
    id: 'department',
    step: '03',
    label: 'Department',
    shortRole: 'Policy Routing',
    detail:
      'Deterministic Category Master rules assign the responsible municipal department, jurisdiction, and SLA target.',
    accent: 'var(--ls-brand)',
    icon: (
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
        <path d="M3 21h18M5 21V9l7-4 7 4v12M9 13h.01M15 13h.01M10 21v-4h4v4" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    ),
  },
  {
    id: 'officer',
    step: '04',
    label: 'Officer',
    shortRole: 'Human Oversight',
    detail:
      'Authorized officers review severity, verify AI recommendations, approve sensitive actions, and issue work orders.',
    accent: 'var(--ls-state-warning-fg)',
    icon: (
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
        <path d="M12 3l7 3v5c0 5-3.1 8.5-7 10-3.9-1.5-7-5-7-10V6l7-3Z" strokeLinejoin="round" />
        <path d="M9 12l2 2 4-4" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    ),
  },
  {
    id: 'contractor',
    step: '05',
    label: 'Contractor',
    shortRole: 'Field Execution',
    detail:
      'Assigned field team receives the work order, acknowledges availability, and performs on-site repair work.',
    accent: 'var(--ls-brand)',
    icon: (
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
        <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76Z" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    ),
  },
  {
    id: 'evidence',
    step: '06',
    label: 'Evidence',
    shortRole: 'Proof Check',
    detail:
      'Completion photos, timestamps, and location proof are recorded alongside original attachments for officer audit.',
    accent: 'var(--ls-state-info-fg)',
    icon: (
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
        <rect x="3" y="5" width="18" height="14" rx="2" />
        <circle cx="9" cy="11" r="2" />
        <path d="M21 16l-5-5-6 6" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    ),
  },
  {
    id: 'resolution',
    step: '07',
    label: 'Resolution',
    shortRole: 'Citizen Verified',
    detail:
      'Verified outcome updates the receipt timeline. Citizens can rate the resolution or reopen via formal dispute.',
    accent: 'var(--ls-state-success-fg)',
    icon: (
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
        <circle cx="12" cy="12" r="9" />
        <path d="M8.5 12.2l2.3 2.3 4.8-4.8" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    ),
  },
]

export const EcosystemWorkflowDiagram: React.FC = () => {
  const [selectedId, setSelectedId] = useState<string>('sahayak')
  const activeIdx = WORKFLOW_NODES.findIndex((n) => n.id === selectedId)
  const activeNode = WORKFLOW_NODES[activeIdx] || WORKFLOW_NODES[0]

  return (
    <div className="relative overflow-hidden rounded-3xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 shadow-[0_20px_50px_-30px_rgba(18,38,58,0.22)] sm:p-8">
      <div className="ls-grid-bg pointer-events-none absolute inset-0 opacity-45" aria-hidden="true" />

      {/* Desktop horizontal connected node graph */}
      <div className="relative z-10 hidden lg:block">
        {/* Continuous SVG animated connecting line underneath all 7 nodes */}
        <svg
          viewBox="0 0 1000 32"
          preserveAspectRatio="none"
          aria-hidden="true"
          className="pointer-events-none absolute left-[7%] right-[7%] top-[28px] h-8 w-[86%]"
        >
          <path
            d="M 0 16 L 1000 16"
            stroke="var(--ls-divider)"
            strokeWidth="3"
            strokeLinecap="round"
            fill="none"
          />
          <path
            d="M 0 16 L 1000 16"
            stroke="var(--ls-brand)"
            strokeWidth="3"
            strokeLinecap="round"
            strokeDasharray="10 14"
            className="ls-dash-anim"
            fill="none"
          />
          {/* Progress fill up to active node */}
          <path
            d={`M 0 16 L ${(activeIdx / (WORKFLOW_NODES.length - 1)) * 1000} 16`}
            stroke="var(--ls-brand)"
            strokeWidth="3.5"
            strokeLinecap="round"
            fill="none"
            style={{ transition: 'd 0.35s ease' }}
          />
        </svg>

        <div className="relative grid grid-cols-7 gap-2">
          {WORKFLOW_NODES.map((node, idx) => {
            const isSelected = node.id === selectedId
            const isPassed = idx <= activeIdx
            return (
              <button
                key={node.id}
                type="button"
                onClick={() => setSelectedId(node.id)}
                onMouseEnter={() => setSelectedId(node.id)}
                aria-pressed={isSelected}
                className="group flex flex-col items-center text-center focus-visible:outline-none"
              >
                <span
                  className={`relative flex h-14 w-14 items-center justify-center rounded-2xl border-2 transition-all duration-300 ${
                    isSelected
                      ? 'scale-110 border-[var(--ls-brand)] bg-[var(--ls-brand)] text-[var(--ls-on-brand)] shadow-[0_12px_28px_-10px_rgba(29,91,121,0.55)]'
                      : isPassed
                        ? 'border-[var(--ls-brand)]/60 bg-[var(--ls-surface)] text-[var(--ls-brand)] shadow-xs'
                        : 'border-[var(--ls-divider)] bg-[var(--ls-canvas)] text-[var(--ls-muted)] hover:border-[var(--ls-brand)]/50'
                  }`}
                >
                  {node.icon}
                  {isSelected ? (
                    <span
                      aria-hidden="true"
                      className="ls-node-ping absolute inset-0 rounded-2xl border-2 border-[var(--ls-brand)]"
                    />
                  ) : null}
                </span>

                <span className="mt-3 font-mono text-[10px] font-bold text-[var(--ls-muted)]">
                  {node.step}
                </span>
                <span
                  className={`mt-0.5 text-sm font-semibold transition-colors ${
                    isSelected ? 'text-[var(--ls-brand)]' : 'text-[var(--ls-ink)]'
                  }`}
                >
                  {node.label}
                </span>
                <span className="text-[11px] text-[var(--ls-muted)]">{node.shortRole}</span>
              </button>
            )
          })}
        </div>
      </div>

      {/* Tablet & Mobile vertical connected pipeline spine */}
      <div className="relative z-10 lg:hidden">
        <div
          aria-hidden="true"
          className="absolute bottom-6 left-6 top-6 w-0.5 bg-[var(--ls-divider)]"
        />
        <div className="space-y-3">
          {WORKFLOW_NODES.map((node) => {
            const isSelected = node.id === selectedId
            return (
              <button
                key={node.id}
                type="button"
                onClick={() => setSelectedId(node.id)}
                className={`relative flex w-full items-start gap-4 rounded-2xl p-2.5 text-left transition ${
                  isSelected ? 'bg-[var(--ls-surface-subtle)]' : 'hover:bg-[var(--ls-surface-subtle)]/60'
                }`}
              >
                <span
                  className={`relative z-10 flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border-2 transition ${
                    isSelected
                      ? 'border-[var(--ls-brand)] bg-[var(--ls-brand)] text-[var(--ls-on-brand)] shadow-sm'
                      : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-brand)]'
                  }`}
                >
                  {node.icon}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-[10px] font-bold text-[var(--ls-brand)]">
                      {node.step}
                    </span>
                    <span className="text-sm font-semibold text-[var(--ls-ink)]">{node.label}</span>
                    <span className="text-[11px] text-[var(--ls-muted)]">· {node.shortRole}</span>
                  </div>
                  {isSelected ? (
                    <p className="mt-1 text-xs leading-relaxed text-[var(--ls-ink-secondary)]">
                      {node.detail}
                    </p>
                  ) : null}
                </div>
              </button>
            )
          })}
        </div>
      </div>

      {/* Live interactive detail readout rail below desktop graph */}
      <div className="relative z-10 mt-8 hidden items-center justify-between gap-6 rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)]/90 px-6 py-4 backdrop-blur-sm lg:flex">
        <div className="flex items-center gap-4">
          <span className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-[var(--ls-brand)] text-[var(--ls-on-brand)]">
            {activeNode.icon}
          </span>
          <div>
            <div className="flex items-center gap-2">
              <span className="font-mono text-xs font-bold text-[var(--ls-brand)]">
                STAGE {activeNode.step}
              </span>
              <span className="text-base font-semibold text-[var(--ls-ink)]">
                {activeNode.label}
              </span>
              <span className="rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2 py-0.5 text-[10px] font-semibold text-[var(--ls-muted)]">
                {activeNode.shortRole}
              </span>
            </div>
            <p className="mt-0.5 max-w-3xl text-sm text-[var(--ls-ink-secondary)]">
              {activeNode.detail}
            </p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1.5 font-mono text-xs text-[var(--ls-muted)]">
          <span>{activeIdx + 1}</span>
          <span>/</span>
          <span>{WORKFLOW_NODES.length}</span>
        </div>
      </div>
    </div>
  )
}
