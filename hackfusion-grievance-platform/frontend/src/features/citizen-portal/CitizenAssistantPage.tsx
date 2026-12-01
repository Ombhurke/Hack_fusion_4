import React, { useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { EmergencyCallButton } from '../../components/EmergencyCallButton'
import { HumanSupportQueueCard } from '../../components/SystemStates'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { useLocale } from '../../i18n/localeContextState'
import { buildStandaloneCitizenNav } from './citizenNav'

const CitizenAssistantContent: React.FC<{ initialVoiceMode?: boolean }> = ({
  initialVoiceMode = false,
}) => {
  const { t } = useLocale()
  const [voiceMode, setVoiceMode] = useState(initialVoiceMode)
  const [draftInput, setDraftInput] = useState('')
  const [showHumanSupport, setShowHumanSupport] = useState(false)
  const { navItems, extraNavItems } = buildStandaloneCitizenNav('assistant')

  return (
    <WorkspaceShell
      workspaceLabel="CITIZEN WORKSPACE"
      breadcrumb="LOKSUNO / CITIZEN"
      title={voiceMode ? 'LokSuno Voice Assistant' : t('assistant.heading')}
      subtitle="Describe your issue in English, Hindi, or Marathi. The assistant helps prepare a structured draft for the standard grievance form."
      navItems={navItems}
      extraNavItems={extraNavItems}
      showEmergencyCall={true}
      headerAction={
        <div className="inline-flex rounded-md border border-[var(--ls-border)] bg-white p-0.5">
          <button
            type="button"
            onClick={() => setVoiceMode(false)}
            className={`rounded px-3 py-1.5 text-xs font-semibold transition-colors ${
              !voiceMode
                ? 'bg-[var(--ls-brand-800)] text-white'
                : 'text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]'
            }`}
          >
            Text Mode
          </button>
          <button
            type="button"
            onClick={() => setVoiceMode(true)}
            className={`rounded px-3 py-1.5 text-xs font-semibold transition-colors ${
              voiceMode
                ? 'bg-[var(--ls-brand-800)] text-white'
                : 'text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]'
            }`}
          >
            Voice Mode
          </button>
        </div>
      }
    >
      <div className="space-y-5">
        <div className="rounded-md border border-red-200 bg-[#FDECEC]/65 px-4 py-3 text-xs text-[var(--ls-ink)] space-y-1">
          <span className="inline-flex rounded-full border border-amber-300 bg-[#FDF2D6] px-2.5 py-0.5 font-semibold text-[#92400E]">
            {'Service not connected (Phase 1 AI Agent pending)'}
          </span>
          <p className="font-bold text-[var(--ls-brand-800)]">{t('assistant.pendingAiTitle')}</p>
          <p className="text-[var(--ls-muted)]">
            You can still describe your issue below or open the guided standard form directly.
          </p>
        </div>

        <HumanSupportQueueCard onUseStandardForm={() => window.location.assign('/?view=new_grievance')} />

        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 space-y-4">
          <label htmlFor="ai-composer" className="block text-sm font-semibold text-[var(--ls-ink)]">
            Describe your grievance
          </label>
          <textarea
            id="ai-composer"
            rows={3}
            value={draftInput}
            onChange={(e) => setDraftInput(e.target.value)}
            placeholder={t('assistant.inputPlaceholder')}
            className="w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3.5 py-2.5 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
          />
          {voiceMode && (
            <div className="flex items-center justify-between rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] px-4 py-2.5 text-xs">
              <span className="font-semibold text-[var(--ls-brand-800)]">
                Voice Mode: Staged (Pending AI orchestration)
              </span>
              <span className="text-[var(--ls-muted)]">{'English · हिन्दी · मराठी'}</span>
            </div>
          )}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <button
              type="button"
              onClick={() => setShowHumanSupport((s) => !s)}
              className="rounded-md border border-[var(--ls-border)] bg-white px-3.5 py-2 text-xs font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
            >
              {showHumanSupport ? 'Hide Human Support Info' : 'Request Human Support'}
            </button>
            <div className="flex items-center gap-2">
              <a
                href="/?view=new_grievance"
                className="rounded-md border border-[var(--ls-border)] bg-white px-3.5 py-2 text-xs font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
              >
                Open Standard Form
              </a>
              <button
                type="button"
                disabled
                title={t('assistant.pendingAiTitle')}
                className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-xs font-semibold text-white opacity-50 cursor-not-allowed"
              >
                Send (Pending AI)
              </button>
            </div>
          </div>
        </div>

        <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 space-y-3">
          <h2 className="ls-serif text-lg font-bold text-[var(--ls-ink)]">
            {t('assistant.draftPreviewHeading')}
          </h2>
          <p className="text-xs text-[var(--ls-muted)]">
            Structured category, department, jurisdiction, and summary preview will appear here
            before submission.
          </p>
          <div className="overflow-hidden rounded-md border border-[var(--ls-border)]">
            <table className="w-full text-left text-xs">
              <tbody className="divide-y divide-[var(--ls-border)]">
                <tr>
                  <th className="w-36 bg-[var(--ls-surface-paper)] px-3.5 py-2 font-semibold text-[var(--ls-ink)]">
                    Title
                  </th>
                  <td className="px-3.5 py-2 text-[var(--ls-muted)]">
                    {draftInput.trim() ? draftInput.trim().slice(0, 80) : 'Awaiting input...'}
                  </td>
                </tr>
                <tr>
                  <th className="bg-[var(--ls-surface-paper)] px-3.5 py-2 font-semibold text-[var(--ls-ink)]">
                    Routing
                  </th>
                  <td className="px-3.5 py-2 text-[var(--ls-muted)]">
                    Selected in Standard Grievance Form
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section className="flex flex-wrap items-center justify-between gap-4 rounded-lg border border-[var(--ls-brand-800)]/40 bg-[#FDECEC]/45 p-5">
          <div className="space-y-1">
            <h2 className="ls-serif text-lg font-bold text-[var(--ls-brand-800)]">
              {t('assistant.emergencyHeading')}
            </h2>
            <p className="text-xs text-[var(--ls-ink)]">
              For life-threatening situations or urgent public safety threats, call 112 directly.
            </p>
          </div>
          <EmergencyCallButton variant="solid" />
        </section>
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
