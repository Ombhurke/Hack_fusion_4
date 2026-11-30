import React from 'react'
import { AccessibilitySettingsPanel } from '../../components/AccessibilitySettingsPanel'
import { EmergencyCallButton } from '../../components/EmergencyCallButton'
import { HumanSupportQueueCard } from '../../components/SystemStates'
import { PublicLayout } from '../../layouts/PublicLayout'

export const HelpAndSupportPage: React.FC = () => (
  <PublicLayout activePath="/help">
    <div className="mx-auto max-w-4xl px-4 py-8 sm:px-6 lg:px-8 space-y-6">
      <div className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:p-8 space-y-4">
        <p className="text-xs font-semibold uppercase tracking-wider text-[var(--ls-brand-700)]">
          Support &amp; Guidance
        </p>
        <h1 className="text-2xl font-bold text-[var(--ls-ink)]">Help, FAQ &amp; Human Support</h1>
        <p className="text-sm text-[var(--ls-muted)]">
          Find answers on submitting grievances, tracking progress, attaching evidence, or reaching
          emergency services.
        </p>
        <div className="flex flex-wrap items-center gap-3 pt-2">
          <EmergencyCallButton />
          <a
            href="/login"
            className="rounded-lg bg-[var(--ls-brand-800)] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
          >
            Sign in to report an issue
          </a>
        </div>
      </div>

      <HumanSupportQueueCard onUseStandardForm={() => window.location.assign('/login')} />

      <section className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 space-y-4">
        <h2 className="text-lg font-bold text-[var(--ls-ink)]">Frequently Asked Questions</h2>
        <div className="space-y-3 text-sm">
          <div>
            <h3 className="font-semibold text-[var(--ls-ink)]">
              How do I track my submitted grievance?
            </h3>
            <p className="mt-1 text-[var(--ls-muted)]">
              Use the Track Request page with your reference code (e.g. LS-2026-...) or sign in to
              view your full timeline and department messages.
            </p>
          </div>
          <div>
            <h3 className="font-semibold text-[var(--ls-ink)]">
              Is my sensitive complaint or exact location public?
            </h3>
            <p className="mt-1 text-[var(--ls-muted)]">
              No. Sensitive complaints and personal contact details are isolated in restricted tables
              and never displayed in public maps or public tracking views.
            </p>
          </div>
        </div>
      </section>
    </div>
  </PublicLayout>
)

export const PrivacyPolicyPage: React.FC = () => (
  <PublicLayout activePath="/policies/privacy">
    <div className="mx-auto max-w-4xl px-4 py-8 sm:px-6 lg:px-8">
      <article className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:p-8 space-y-4">
        <p className="text-xs font-semibold uppercase tracking-wider text-[var(--ls-brand-700)]">
          Governance &amp; Privacy
        </p>
        <h1 className="text-2xl font-bold text-[var(--ls-ink)]">Privacy Policy</h1>
        <p className="text-sm leading-relaxed text-[var(--ls-muted)]">
          LokSuno separates public-safe grievance summaries from private citizen contact details,
          raw complaint narratives, and precise GPS coordinates. Access is enforced through
          row-level security and explicit consent records.
        </p>
        <h2 className="text-base font-semibold text-[var(--ls-ink)]">Consent &amp; Retention</h2>
        <p className="text-sm leading-relaxed text-[var(--ls-muted)]">
          Citizens can review, grant, or revoke optional consent purposes (such as GPS location
          sharing) from their Profile and Privacy Preferences page.
        </p>
      </article>
    </div>
  </PublicLayout>
)

export const TermsOfUsePage: React.FC = () => (
  <PublicLayout activePath="/policies/terms">
    <div className="mx-auto max-w-4xl px-4 py-8 sm:px-6 lg:px-8">
      <article className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:p-8 space-y-4">
        <p className="text-xs font-semibold uppercase tracking-wider text-[var(--ls-brand-700)]">
          Platform Terms
        </p>
        <h1 className="text-2xl font-bold text-[var(--ls-ink)]">Terms of Use</h1>
        <p className="text-sm leading-relaxed text-[var(--ls-muted)]">
          LokSuno is a civic grievance redressal portal. For life-threatening emergencies, always
          dial 112 directly rather than submitting a non-emergency grievance.
        </p>
      </article>
    </div>
  </PublicLayout>
)

export const AccessibilityStatementPage: React.FC = () => (
  <PublicLayout activePath="/accessibility">
    <div className="mx-auto max-w-4xl px-4 py-8 sm:px-6 lg:px-8 space-y-6">
      <article className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:p-8 space-y-4">
        <p className="text-xs font-semibold uppercase tracking-wider text-[var(--ls-brand-700)]">
          WCAG 2.1 AA Baseline
        </p>
        <h1 className="text-2xl font-bold text-[var(--ls-ink)]">Accessibility Statement</h1>
        <p className="text-sm leading-relaxed text-[var(--ls-muted)]">
          LokSuno supports keyboard-only navigation, visible focus indicators, text-size scaling,
          high-contrast mode, reduced-motion preferences, and multilingual support in English,
          Hindi, and Marathi.
        </p>
      </article>

      <div className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6">
        <AccessibilitySettingsPanel />
      </div>
    </div>
  </PublicLayout>
)
