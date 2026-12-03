import React, { useState } from 'react'
import { AccessibilitySettingsPanel } from '../../components/AccessibilitySettingsPanel'
import { EmergencyCallButton } from '../../components/EmergencyCallButton'
import { HumanSupportQueueCard } from '../../components/SystemStates'
import { PublicLayout } from '../../layouts/PublicLayout'

const FAQ_ITEMS = [
  {
    q: 'How do I submit a grievance on LokSuno?',
    a: 'Go to Services or sign in to open the guided grievance form. Choose the category, enter details and locality, attach optional photos or documents, and submit to receive your tracking ID.',
  },
  {
    q: 'How can I track my request?',
    a: 'Use the Track Request page with your reference code (e.g. LS-2026-...) for public status lookup, or sign in to view your full timeline and department messages.',
  },
  {
    q: 'Can I upload photos or other evidence?',
    a: 'Yes. Supporting photos, videos, and documents can be attached during submission or added later on your grievance detail screen.',
  },
  {
    q: 'How is my information kept private?',
    a: 'Sensitive complaints and personal contact details are isolated in restricted tables and never displayed on public maps or public tracking views.',
  },
]

export const HelpAndSupportPage: React.FC = () => {
  const [openIndex, setOpenIndex] = useState<number>(0)

  const handleBack = () => {
    if (typeof window === 'undefined') return
    if (window.history.length > 1) {
      window.history.back()
    } else {
      window.location.assign('/')
    }
  }

  return (
    <main
      id="main-content"
      className="min-h-screen w-full bg-[var(--ls-canvas)] px-4 py-8 sm:px-8 lg:px-12"
    >
      <div className="mx-auto w-full max-w-7xl space-y-8">
        <div>
          <button
            type="button"
            onClick={handleBack}
            className="inline-flex items-center gap-2 rounded-lg border border-[var(--ls-border)] bg-white px-4 py-2 text-sm font-semibold text-[var(--ls-brand-800)] shadow-xs transition hover:bg-[var(--ls-surface-paper)]"
          >
            <span aria-hidden="true">&larr;</span>
            <span>Back</span>
          </button>
        </div>

        <div className="grid grid-cols-1 gap-6 border-b border-[var(--ls-border-strong)] pb-6 lg:grid-cols-12 lg:items-center">
          <div className="space-y-3 lg:col-span-7">
            <h1 className="ls-serif text-3xl font-bold text-[var(--ls-ink)] sm:text-4xl">
              Help, FAQ &amp; Human Support
            </h1>
            <p className="text-sm leading-relaxed text-[var(--ls-muted)]">
              Get help using LokSuno. Find answers to common questions, learn how to submit and
              track requests, and understand how your information is protected.
            </p>
            <div className="pt-1">
              <a
                href="/login"
                className="inline-flex rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
              >
                Sign in to report an issue
              </a>
            </div>
          </div>

          <div className="rounded-lg border border-[var(--ls-brand-800)]/45 bg-[var(--ls-surface)] p-5 lg:col-span-5">
            <div className="flex items-start gap-4">
              <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-md bg-[var(--ls-brand-800)] text-white">
                <svg viewBox="0 0 24 24" className="h-6 w-6" fill="currentColor" aria-hidden="true">
                  <path d="M2 3.5A1.5 1.5 0 013.5 2h1.15a1.5 1.5 0 011.46 1.18l.72 3.22a1.5 1.5 0 01-1.05 1.77l-.94.27a11.54 11.54 0 006.25 6.25l.27-.94a1.5 1.5 0 011.77-1.05l3.22.72A1.5 1.5 0 0118 15.35V16.5a1.5 1.5 0 01-1.5 1.5H15A13.02 13.02 0 012.43 8.33 13 13 0 012 5V3.5z" />
                </svg>
              </span>
              <div className="space-y-1">
                <p className="text-xs font-semibold text-[var(--ls-ink)]">In case of an emergency</p>
                <p className="ls-serif text-2xl font-bold text-[var(--ls-brand-800)]">Call 112</p>
                <p className="text-xs text-[var(--ls-muted)]">
                  For immediate assistance (police, fire, or medical).
                </p>
                <div className="pt-1">
                  <EmergencyCallButton size="sm" variant="outline" />
                </div>
              </div>
            </div>
          </div>
        </div>

        <HumanSupportQueueCard onUseStandardForm={() => window.location.assign('/login')} />

        <section className="space-y-3">
          <h2 className="ls-serif text-2xl font-bold text-[var(--ls-ink)]">
            Frequently Asked Questions
          </h2>
          <p className="text-sm text-[var(--ls-muted)]">
            Quick answers to common questions about using LokSuno.
          </p>
          <div className="divide-y divide-[var(--ls-border)] rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)]">
            {FAQ_ITEMS.map((item, idx) => {
              const isOpen = openIndex === idx
              return (
                <div key={item.q}>
                  <button
                    type="button"
                    aria-expanded={isOpen}
                    onClick={() => setOpenIndex(isOpen ? -1 : idx)}
                    className="flex w-full items-center justify-between gap-4 px-5 py-3.5 text-left text-sm font-bold text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
                  >
                    <span>{item.q}</span>
                    <span className="text-xs text-[var(--ls-muted)]">{isOpen ? '▲' : '▼'}</span>
                  </button>
                  {isOpen && (
                    <div className="border-t border-[var(--ls-border)] bg-[var(--ls-surface-paper)]/45 px-5 py-3.5 text-sm leading-relaxed text-[var(--ls-muted)]">
                      {item.a}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        </section>

        <section className="space-y-3">
          <h2 className="ls-serif text-2xl font-bold text-[var(--ls-ink)]">
            More Help &amp; Information
          </h2>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {[
              { href: '/track', title: 'Track Request', desc: 'Check the status of a submitted grievance using your request ID.' },
              { href: '/services', title: 'Services', desc: 'View all civic services and the types of issues you can report.' },
              { href: '/policies/privacy', title: 'Privacy Policy', desc: 'Learn how we collect, use, and protect your information.' },
              { href: '/policies/terms', title: 'Terms of Use', desc: 'Understand the terms and conditions for using LokSuno.' },
              { href: '/accessibility', title: 'Accessibility', desc: 'Information on accessibility features and inclusive use of the portal.' },
            ].map((card) => (
              <a
                key={card.href}
                href={card.href}
                className="flex items-center justify-between gap-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 hover:border-[var(--ls-brand-800)]"
              >
                <div>
                  <p className="text-sm font-bold text-[var(--ls-brand-800)] underline underline-offset-4">
                    {card.title}
                  </p>
                  <p className="mt-1 text-xs text-[var(--ls-muted)]">{card.desc}</p>
                </div>
                <span className="text-sm font-bold text-[var(--ls-brand-800)]">&rarr;</span>
              </a>
            ))}
          </div>
        </section>
      </div>
    </main>
  )
}

export const PrivacyPolicyPage: React.FC = () => (
  <PublicLayout activePath="/policies/privacy">
    <div className="mx-auto max-w-4xl px-4 py-8 sm:px-6 lg:px-8 space-y-6">
      <p className="text-xs text-[var(--ls-muted)]">
        <a href="/" className="text-[var(--ls-brand-800)] hover:underline">Home</a> &rsaquo; Policies
        &rsaquo; Privacy &amp; DPDP Policy
      </p>

      <article className="space-y-6">
        <div className="border-b border-[var(--ls-border-strong)] pb-4">
          <h1 className="ls-serif text-3xl font-bold text-[var(--ls-ink)] sm:text-4xl">
            Privacy Policy
          </h1>
          <p className="mt-1.5 text-sm text-[var(--ls-muted)]">
            How LokSuno separates, protects, anonymises, and retains civic grievance data under
            the Digital Personal Data Protection (DPDP) Act, 2023.
          </p>
        </div>

        <section className="space-y-2 border-b border-[var(--ls-border)] pb-5">
          <h2 className="ls-serif text-xl font-bold text-[var(--ls-ink)]">Our Commitment</h2>
          <p className="text-sm leading-relaxed text-[var(--ls-muted)]">
            LokSuno separates public-safe grievance summaries from private citizen contact details,
            raw complaint narratives, and precise GPS coordinates. Access is enforced through
            row-level security and explicit consent records.
          </p>
        </section>

        <section className="space-y-2 border-b border-[var(--ls-border)] pb-5">
          <h2 className="ls-serif text-xl font-bold text-[var(--ls-ink)]">Data Minimization &amp; Consent</h2>
          <p className="text-sm leading-relaxed text-[var(--ls-muted)]">
            Citizens can review, grant, or revoke optional consent purposes (such as GPS location
            sharing) from their Profile and Privacy Preferences page.
          </p>
        </section>

        <section className="space-y-2 border-b border-[var(--ls-border)] pb-5">
          <h2 className="ls-serif text-xl font-bold text-[var(--ls-ink)]">
            Anonymisation &amp; k = 5 Spatial Privacy Threshold
          </h2>
          <p className="text-sm leading-relaxed text-[var(--ls-muted)]">
            Public analytics, heatmaps, and choropleth summaries apply a k = 5 anonymity threshold:
            aggregate counts fewer than 5 records are suppressed so individuals cannot be identified.
          </p>
        </section>

        <section className="space-y-3">
          <h2 className="ls-serif text-xl font-bold text-[var(--ls-ink)]">Retention Policy</h2>
          <div className="overflow-x-auto rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)]">
            <table className="w-full text-left text-xs">
              <thead className="bg-[var(--ls-brand-800)] text-white">
                <tr>
                  <th className="px-4 py-2.5 font-semibold">Data / Record</th>
                  <th className="px-4 py-2.5 font-semibold">Retention Period</th>
                  <th className="px-4 py-2.5 font-semibold">Purpose</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--ls-border)] text-[var(--ls-ink)]">
                <tr>
                  <td className="px-4 py-2.5 font-medium">Grievance records</td>
                  <td className="px-4 py-2.5">Statutory retention schedule</td>
                  <td className="px-4 py-2.5">Service delivery, audit, and dispute resolution</td>
                </tr>
                <tr>
                  <td className="px-4 py-2.5 font-medium">Supporting media</td>
                  <td className="px-4 py-2.5">Metadata stripped on upload</td>
                  <td className="px-4 py-2.5">Verification and resolution</td>
                </tr>
                <tr>
                  <td className="px-4 py-2.5 font-medium">Aggregated / anonymised data</td>
                  <td className="px-4 py-2.5">De-identified summaries</td>
                  <td className="px-4 py-2.5">Civic planning and performance transparency</td>
                </tr>
              </tbody>
            </table>
          </div>
          <a href="/" className="inline-flex text-sm font-semibold text-[var(--ls-brand-800)] underline">
            &larr; Back to home
          </a>
        </section>
      </article>
    </div>
  </PublicLayout>
)

export const TermsOfUsePage: React.FC = () => (
  <PublicLayout activePath="/policies/terms">
    <div className="mx-auto max-w-4xl px-4 py-8 sm:px-6 lg:px-8 space-y-6">
      <article className="space-y-5">
        <div className="border-b border-[var(--ls-border-strong)] pb-4">
          <h1 className="ls-serif text-3xl font-bold text-[var(--ls-brand-800)] sm:text-4xl">
            Terms of Use
          </h1>
          <p className="mt-1 text-sm text-[var(--ls-muted)]">
            These Terms govern your use of LokSuno, the civic grievance portal.
          </p>
        </div>

        <section className="space-y-2 border-b border-[var(--ls-border)] pb-4">
          <h2 className="ls-serif text-lg font-bold text-[var(--ls-ink)]">1. Civic Grievance Scope</h2>
          <p className="text-sm leading-relaxed text-[var(--ls-muted)]">
            LokSuno is a civic grievance redressal portal. For life-threatening emergencies, always
            dial 112 directly rather than submitting a non-emergency grievance.
          </p>
        </section>

        <section className="space-y-2 border-b border-[var(--ls-border)] pb-4">
          <h2 className="ls-serif text-lg font-bold text-[var(--ls-ink)]">2. Acceptable Use</h2>
          <p className="text-sm leading-relaxed text-[var(--ls-muted)]">
            Citizens agree to submit accurate civic grievances in good faith. Authorized officers
            and supervisors use the portal strictly for official duties while protecting private PII.
          </p>
        </section>

        <a href="/" className="inline-flex text-sm font-semibold text-[var(--ls-brand-800)] underline">
          &larr; Back to home
        </a>
      </article>
    </div>
  </PublicLayout>
)

export const AccessibilityStatementPage: React.FC = () => (
  <PublicLayout activePath="/accessibility">
    <div className="mx-auto max-w-4xl px-4 py-8 sm:px-6 lg:px-8 space-y-6">
      <p className="text-xs text-[var(--ls-muted)]">
        <a href="/" className="text-[var(--ls-brand-800)] hover:underline">Home</a> &rsaquo;
        Accessibility Statement
      </p>

      <article className="space-y-5">
        <div className="border-b-2 border-[var(--ls-brand-800)] pb-4">
          <h1 className="ls-serif text-3xl font-bold text-[var(--ls-ink)] sm:text-4xl">
            Accessibility Statement
          </h1>
          <p className="mt-1.5 text-sm text-[var(--ls-muted)]">
            LokSuno supports keyboard-only navigation, visible focus indicators, text-size scaling,
            high-contrast mode, reduced-motion preferences, and multilingual support in English,
            Hindi, and Marathi (WCAG 2.1 AA baseline).
          </p>
        </div>

        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6">
          <AccessibilitySettingsPanel />
        </div>
      </article>
    </div>
  </PublicLayout>
)
