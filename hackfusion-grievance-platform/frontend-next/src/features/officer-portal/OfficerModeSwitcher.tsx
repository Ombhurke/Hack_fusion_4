'use client'
import React, { useMemo, useState } from 'react'
import { navigateSpa } from '../ai-support/tourEngine'

export type OfficerExecutionMode = 'manual' | 'agentic'

const STORAGE_KEY = 'loksuno_officer_execution_mode'

function writeStoredOfficerMode(mode: OfficerExecutionMode): void {
  if (typeof window === 'undefined') return
  try {
    window.sessionStorage.setItem(STORAGE_KEY, mode)
  } catch {
    // ignore storage errors
  }
}

export interface OfficerModeSwitcherProps {
  currentPath?: string
  compact?: boolean
}

export const OfficerModeSwitcher: React.FC<OfficerModeSwitcherProps> = ({
  currentPath,
  compact = true,
}) => {
  const path = currentPath ?? (typeof window !== 'undefined' ? window.location.pathname : '/officer')
  const search = typeof window !== 'undefined' ? window.location.search : ''
  const isAgenticQuery = new URLSearchParams(search).get('mode') === 'agentic'
  const isAiCompanion =
    !path.startsWith('/officer/ai/operations') &&
    (path === '/officer/ai' || path.startsWith('/officer/ai-capabilities'))
  const activeMode: OfficerExecutionMode =
    path.startsWith('/officer/agentic') || isAiCompanion || isAgenticQuery ? 'agentic' : 'manual'
  const [pendingMode, setPendingMode] = useState<OfficerExecutionMode | null>(null)

  const transitionCopy = useMemo(() => {
    if (pendingMode === 'agentic') {
      return {
        title: 'Switch to Agentic AI Mode?',
        body: 'You are entering the real-time 3D Agentic Operations Command Center. Switching modes will NOT reset, delete, recreate, or silently transfer ownership of any grievance, assignment, or pending approval. Both modes operate on the same live database records.',
        confirmLabel: 'Enter Agentic Mode',
      }
    }
    return {
      title: 'Return to Manual Operations Mode?',
      body: 'You are returning to the standard officer workspace where you directly execute reviews, contractor assignments, and verifications. Any active background records remain intact in the same database.',
      confirmLabel: 'Switch to Manual Mode',
    }
  }, [pendingMode])

  const requestSwitch = (target: OfficerExecutionMode) => {
    if (target === activeMode) return
    setPendingMode(target)
  }

  const confirmSwitch = () => {
    if (!pendingMode) return
    const target = pendingMode
    setPendingMode(null)
    writeStoredOfficerMode(target)
    if (target === 'agentic') {
      navigateSpa('/officer/agentic')
    } else if (typeof window !== 'undefined' && window.location.pathname.startsWith('/officer/grievances')) {
      const params = new URLSearchParams(window.location.search)
      params.delete('mode')
      const qs = params.toString()
      navigateSpa(qs ? `${window.location.pathname}?${qs}` : window.location.pathname)
    } else {
      navigateSpa('/officer')
    }
  }

  return (
    <>
      <div
        role="group"
        aria-label="Officer execution mode"
        className="inline-flex items-center rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-0.5 shadow-2xs"
      >
        <button
          type="button"
          onClick={() => requestSwitch('manual')}
          aria-pressed={activeMode === 'manual'}
          title="Manual Operations Mode (Officer-controlled)"
          className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-semibold transition-all ${
            activeMode === 'manual'
              ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)] shadow-xs'
              : 'text-[var(--ls-ink-secondary)] hover:text-[var(--ls-ink)]'
          }`}
        >
          <svg viewBox="0 0 20 20" className="h-3.5 w-3.5 shrink-0" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
            <circle cx="10" cy="6.5" r="3" />
            <path d="M4 16.5c0-3 2.7-5 6-5s6 2 6 5" strokeLinecap="round" />
          </svg>
          <span className={compact ? 'hidden md:inline' : ''}>Manual</span>
        </button>

        <button
          type="button"
          onClick={() => requestSwitch('agentic')}
          aria-pressed={activeMode === 'agentic'}
          title="Agentic AI Operations Mode (3D Command Center)"
          className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-semibold transition-all ${
            activeMode === 'agentic'
              ? 'bg-[#0e7490] text-[#f0f8ff] shadow-xs ring-1 ring-cyan-300/60'
              : 'text-[var(--ls-ink-secondary)] hover:text-[var(--ls-ink)]'
          }`}
        >
          <span className="relative inline-flex h-2 w-2 shrink-0">
            <span
              className={`absolute inline-flex h-full w-full rounded-full ${
                activeMode === 'agentic' ? 'animate-ping bg-cyan-200 opacity-75' : 'bg-cyan-600/40'
              }`}
            />
            <span
              className={`relative inline-flex h-2 w-2 rounded-full ${
                activeMode === 'agentic' ? 'bg-cyan-200' : 'bg-[#0e7490]'
              }`}
            />
          </span>
          <span className={compact ? 'hidden md:inline' : ''}>Agentic</span>
        </button>
      </div>

      {pendingMode ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="ls-mode-dialog-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/45 p-4 backdrop-blur-[2px]"
          onClick={() => setPendingMode(null)}
        >
          <div
            className="w-full max-w-md space-y-4 rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6 text-[var(--ls-ink)] shadow-[var(--ls-shadow-dialog)]"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="space-y-1.5">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--ls-brand)]">
                Safe Mode Transition
              </span>
              <h2 id="ls-mode-dialog-title" className="text-lg font-semibold text-[var(--ls-ink)]">
                {transitionCopy.title}
              </h2>
              <p className="text-sm leading-relaxed text-[var(--ls-ink-secondary)]">
                {transitionCopy.body}
              </p>
            </div>

            <div className="flex items-center justify-end gap-2 border-t border-[var(--ls-divider)] pt-4">
              <button
                type="button"
                onClick={() => setPendingMode(null)}
                className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-4 py-2 text-xs font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={confirmSwitch}
                className={`rounded-lg px-4 py-2 text-xs font-semibold text-white transition ${
                  pendingMode === 'agentic'
                    ? 'bg-[#0e7490] hover:bg-[#0b5e75]'
                    : 'bg-[var(--ls-brand)] hover:bg-[var(--ls-brand-hover)]'
                }`}
              >
                {transitionCopy.confirmLabel}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </>
  )
}
