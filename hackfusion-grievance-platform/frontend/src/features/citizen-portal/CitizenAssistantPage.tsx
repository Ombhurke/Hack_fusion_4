import React, { useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { EmergencyCallButton } from '../../components/EmergencyCallButton'
import { HumanSupportQueueCard } from '../../components/SystemStates'
import { WorkspaceShell, type WorkspaceNavItem } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { useLocale } from '../../i18n/localeContextState'

const CITIZEN_NAV: WorkspaceNavItem[] = [
  { id: 'dashboard', label: 'Dashboard', href: '/' },
  { id: 'assistant', label: 'AI Assistant', href: '/assistant', active: true },
  { id: 'my_grievances', label: 'My Grievances', href: '/' },
  { id: 'citizen_map', label: 'Map View', href: '/citizen/map' },
  { id: 'settings', label: 'Settings', href: '/citizen/settings' },
]

const CitizenAssistantContent: React.FC<{ initialVoiceMode?: boolean }> = ({
  initialVoiceMode = false,
}) => {
  const { t } = useLocale()
  const [voiceMode, setVoiceMode] = useState(initialVoiceMode)
  const [draftInput, setDraftInput] = useState('')
  const [showHumanSupport, setShowHumanSupport] = useState(false)

  return (
    <WorkspaceShell
      workspaceLabel="CITIZEN WORKSPACE"
      breadcrumb="LOKSUNO / CITIZEN"
      title={voiceMode ? 'LokSuno Voice Assistant' : 'LokSuno AI Assistant'}
      subtitle="Describe your issue in English, Hindi, or Marathi. AI orchestration is staged for Phase 1; standard grievance registration remains available."
      navItems={CITIZEN_NAV}
      showEmergencyCall={true}
      headerAction={
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setVoiceMode((v) => !v)}
            className="rounded-lg border border-[var(--ls-border)] bg-white px-3.5 py-2 text-xs font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
          >
            {voiceMode ? 'Switch to Text Mode' : 'Switch to Voice Mode'}
          </button>
          <a
            href="/"
            className="rounded-lg bg-[var(--ls-brand-800)] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[var(--ls-brand-700)]"
          >
            Standard Grievance Form
          </a>
        </div>
      }
    >
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <section className="flex flex-col justify-between rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 shadow-xs lg:col-span-8 min-h-[420px]">
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-border)] pb-3">
              <span className="inline-flex items-center gap-2 rounded-full bg-amber-50 border border-amber-200 px-3 py-1 text-xs font-semibold text-amber-900">
                Service not connected (Phase 1 AI Agent pending)
              </span>
              {voiceMode && (
                <span className="text-xs font-medium text-[var(--ls-muted)]">
                  Voice status: Not connected
                </span>
              )}
            </div>

            <div className="rounded-xl bg-[var(--ls-brand-50)] p-4 text-sm text-[var(--ls-ink)]">
              <p className="font-semibold text-[var(--ls-brand-900)]">{t('assistant.heading')}</p>
              <p className="mt-1 text-[var(--ls-muted)]">
                Conversational AI intake is prepared here and will connect to the Phase 1 Agentic
                AI backend once deployed. You can submit a grievance right now using the standard
                guided form without waiting for AI.
              </p>
            </div>

            {showHumanSupport && (
              <HumanSupportQueueCard onUseStandardForm={() => window.location.assign('/')} />
            )}
          </div>

          <div className="mt-6 space-y-3 border-t border-[var(--ls-border)] pt-4">
            <label htmlFor="ai-composer" className="block text-xs font-semibold text-[var(--ls-ink)]">
              Describe your grievance
            </label>
            <div className="flex flex-col gap-2 sm:flex-row">
              <textarea
                id="ai-composer"
                rows={2}
                value={draftInput}
                onChange={(e) => setDraftInput(e.target.value)}
                placeholder={t('assistant.inputPlaceholder')}
                className="flex-1 rounded-lg border border-[var(--ls-border)] px-3 py-2 text-sm text-[var(--ls-ink)]"
              />
              <div className="flex flex-col gap-2">
                <button
                  type="button"
                  disabled
                  title={t('assistant.pendingAiTitle')}
                  className="rounded-lg bg-[var(--ls-brand-800)] px-4 py-2 text-xs font-semibold text-white opacity-50 cursor-not-allowed"
                >
                  Send (Pending AI)
                </button>
                <button
                  type="button"
                  onClick={() => setShowHumanSupport((s) => !s)}
                  className="rounded-lg border border-[var(--ls-border)] bg-white px-4 py-2 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
                >
                  Talk to a person
                </button>
              </div>
            </div>
          </div>
        </section>

        <aside className="space-y-4 lg:col-span-4">
          <div className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 space-y-3">
            <h2 className="text-sm font-bold text-[var(--ls-ink)]">
              {t('assistant.draftPreviewHeading')}
            </h2>
            <p className="text-xs text-[var(--ls-muted)]">
              AI-suggested category, department, jurisdiction, and priority will appear here for
              your explicit review before submission.
            </p>
            <a
              href="/"
              className="block w-full rounded-lg bg-[var(--ls-brand-800)] px-4 py-2 text-center text-xs font-semibold text-white hover:bg-[var(--ls-brand-700)]"
            >
              Open Standard Form
            </a>
          </div>

          <div className="rounded-xl border border-red-200 bg-red-50/60 p-5 space-y-2.5">
            <h2 className="text-sm font-bold text-[var(--ls-danger)]">
              {t('assistant.emergencyHeading')}
            </h2>
            <p className="text-xs text-[var(--ls-ink)]">
              For urgent life-safety emergencies, call 112 directly. Emergency calls bypass AI and
              grievance forms.
            </p>
            <EmergencyCallButton fullWidth />
          </div>
        </aside>
      </div>
    </WorkspaceShell>
  )
}

export const CitizenAssistantPage: React.FC<{ initialVoiceMode?: boolean }> = ({
  initialVoiceMode = false,
}) => (
  <AccessibilityProvider>
    <LocaleProvider>
      <CitizenAssistantContent initialVoiceMode={initialVoiceMode} />
    </LocaleProvider>
  </AccessibilityProvider>
)
