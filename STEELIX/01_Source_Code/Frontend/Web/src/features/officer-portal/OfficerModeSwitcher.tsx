import React, { useMemo, useState } from 'react'
import { LayoutDashboard, Network } from 'lucide-react'
import { DEFAULT_ICON_STROKE } from '../../components/icons/iconSizes'
import { Button, ModalDialog } from '../../components/ui'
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
        className="inline-flex items-center rounded-[var(--ls-radius-button)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-0.5"
      >
        <button
          type="button"
          onClick={() => requestSwitch('manual')}
          aria-pressed={activeMode === 'manual'}
          title="Manual Operations Mode (Officer-controlled)"
          className={`inline-flex min-h-7 items-center gap-1.5 rounded-[5px] px-2.5 py-1 text-xs font-medium ls-transition-color ${
            activeMode === 'manual'
              ? 'bg-[var(--ls-surface)] text-[var(--ls-heading)] ring-1 ring-[var(--ls-border)]'
              : 'text-[var(--ls-muted)] hover:text-[var(--ls-ink)]'
          }`}
        >
          <LayoutDashboard size={13} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
          <span className={compact ? 'hidden md:inline' : ''}>Manual</span>
        </button>

        <button
          type="button"
          onClick={() => requestSwitch('agentic')}
          aria-pressed={activeMode === 'agentic'}
          title="Agentic AI Operations Mode (3D Command Center)"
          className={`inline-flex min-h-7 items-center gap-1.5 rounded-[5px] px-2.5 py-1 text-xs font-medium ls-transition-color ${
            activeMode === 'agentic'
              ? 'bg-[var(--ls-surface)] text-[var(--ls-heading)] ring-1 ring-[var(--ls-border)]'
              : 'text-[var(--ls-muted)] hover:text-[var(--ls-ink)]'
          }`}
        >
          <Network size={13} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
          <span className={compact ? 'hidden md:inline' : ''}>Agentic</span>
        </button>
      </div>

      <ModalDialog
        open={Boolean(pendingMode)}
        onClose={() => setPendingMode(null)}
        title={transitionCopy.title}
        description="Safe Mode Transition"
        icon={
          pendingMode === 'agentic' ? (
            <Network size={16} strokeWidth={DEFAULT_ICON_STROKE} />
          ) : (
            <LayoutDashboard size={16} strokeWidth={DEFAULT_ICON_STROKE} />
          )
        }
        size="sm"
        footer={
          <>
            <Button variant="secondary" onClick={() => setPendingMode(null)}>
              Cancel
            </Button>
            <Button variant="primary" onClick={confirmSwitch}>
              {transitionCopy.confirmLabel}
            </Button>
          </>
        }
      >
        <p className="text-sm leading-relaxed text-[var(--ls-ink-secondary)]">
          {transitionCopy.body}
        </p>
      </ModalDialog>
    </>
  )
}
