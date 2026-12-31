/** B05 citizen consultation card (trilingual en/hi/mr, 4 independent clocks, zero closure logic). */

export type ConsultationLocale = 'en' | 'hi' | 'mr'
export type CitizenOutcomeOption = 'confirm' | 'partial' | 'unresolved' | 'unsure'

export interface CitizenConsultationCardProps {
  trackingRef: string
  cycleId: string
  evidenceVersion: number
  locale?: ConsultationLocale
  officialSlaDueIso: string
  acknowledgementDueIso: string
  committedCompletionIso: string
  citizenDueIso: string
  currentOutcome?: CitizenOutcomeOption | null
  disabled?: boolean
  onSubmitOutcome?: (outcome: CitizenOutcomeOption) => void
  onRefreshProofLink?: () => void
}

const LABELS: Record<
  ConsultationLocale,
  {
    heading: string
    subtitle: string
    sla: string
    ack: string
    committed: string
    citizenDue: string
    refresh: string
    confirm: string
    partial: string
    unresolved: string
    unsure: string
    note: string
  }
> = {
  en: {
    heading: 'Repair reported • please verify',
    subtitle: 'Your response is recorded independently. Refreshing this page never extends deadlines.',
    sla: 'Official SLA deadline',
    ack: 'Acknowledgement deadline',
    committed: 'Committed completion',
    citizenDue: 'Your verification deadline',
    refresh: 'Refresh proof link',
    confirm: 'Resolved',
    partial: 'Partially fixed',
    unresolved: 'Not resolved',
    unsure: 'Unsure',
    note: 'The backend policy engine evaluates all gates before any official closure.',
  },
  hi: {
    heading: 'मरम्मत की सूचना दी गई • कृपया पुष्टि करें',
    subtitle: 'आपकी प्रतिक्रिया अलग से दर्ज की जाती है। पेज रीफ्रेश करने से समय-सीमा नहीं बढ़ती।',
    sla: 'आधिकारिक SLA अंतिम तिथि',
    ack: 'पावती समय-सीमा',
    committed: 'अपेक्षित पूर्णता',
    citizenDue: 'आपकी सत्यापन समय-सीमा',
    refresh: 'प्रमाण लिंक रीफ्रेश करें',
    confirm: 'हल हो गया',
    partial: 'आंशिक सुधार',
    unresolved: 'हल नहीं हुआ',
    unsure: 'निश्चित नहीं',
    note: 'किसी भी आधिकारिक समापन से पहले बैकएंड सभी शर्तों की जांच करता है।',
  },
  mr: {
    heading: 'दुरुस्ती नोंदवली • कृपया पडताळणी करा',
    subtitle: 'तुमचा प्रतिसाद स्वतंत्रपणे नोंदवला जातो. पान रीफ्रेश केल्यास मुदत वाढत नाही.',
    sla: 'अधिकृत SLA अंतिम तारीख',
    ack: 'पोचपावती मुदत',
    committed: 'अपेक्षित पूर्तता',
    citizenDue: 'तुमची पडताळणी मुदत',
    refresh: 'पुरावा लिंक रीफ्रेश करा',
    confirm: 'निराकरण झाले',
    partial: 'अंशतः दुरुस्त',
    unresolved: 'निराकरण नाही',
    unsure: 'खात्री नाही',
    note: 'कोणत्याही अधिकृत समाप्तीपूर्वी बॅकएंड सर्व अटींची तपासणी करते.',
  },
}

export function CitizenConsultationCard({
  trackingRef,
  cycleId,
  evidenceVersion,
  locale = 'en',
  officialSlaDueIso,
  acknowledgementDueIso,
  committedCompletionIso,
  citizenDueIso,
  currentOutcome = null,
  disabled = false,
  onSubmitOutcome,
  onRefreshProofLink,
}: CitizenConsultationCardProps) {
  const t = LABELS[locale]
  const options: CitizenOutcomeOption[] = ['confirm', 'partial', 'unresolved', 'unsure']

  return (
    <section
      aria-label={t.heading}
      className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 text-sm text-[var(--ls-heading)]"
    >
      <header className="space-y-1 border-b border-[var(--ls-border)] pb-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-medium text-[var(--ls-heading)]">{t.heading}</h3>
          <span className="font-mono text-[11px] text-[var(--ls-muted)]">
            {trackingRef} · {cycleId} · ev v{evidenceVersion}
          </span>
        </div>
        <p className="text-xs text-[var(--ls-ink-secondary)]">{t.subtitle}</p>
      </header>

      <dl className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
        <div className="rounded border border-[var(--ls-border)] p-2">
          <dt className="text-[var(--ls-muted)]">{t.sla}</dt>
          <dd className="font-mono text-[var(--ls-heading)]">{officialSlaDueIso}</dd>
        </div>
        <div className="rounded border border-[var(--ls-border)] p-2">
          <dt className="text-[var(--ls-muted)]">{t.ack}</dt>
          <dd className="font-mono text-[var(--ls-heading)]">{acknowledgementDueIso}</dd>
        </div>
        <div className="rounded border border-[var(--ls-border)] p-2">
          <dt className="text-[var(--ls-muted)]">{t.committed}</dt>
          <dd className="font-mono text-[var(--ls-heading)]">{committedCompletionIso}</dd>
        </div>
        <div className="rounded border border-[var(--ls-brand)]/30 bg-[var(--ls-surface-subtle)] p-2">
          <dt className="text-[var(--ls-brand)]">{t.citizenDue}</dt>
          <dd className="font-mono font-medium text-[var(--ls-heading)]">{citizenDueIso}</dd>
        </div>
      </dl>

      <div className="flex flex-wrap gap-2">
        {options.map((opt) => {
          const selected = currentOutcome === opt
          return (
            <button
              key={opt}
              type="button"
              disabled={disabled || !onSubmitOutcome}
              aria-pressed={selected}
              onClick={() => onSubmitOutcome?.(opt)}
              className={`rounded-lg border px-3 py-1.5 text-xs font-medium focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)] disabled:opacity-50 ${
                selected
                  ? 'border-[var(--ls-brand)] bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                  : 'border-[var(--ls-border-strong)] bg-[var(--ls-surface)] text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]'
              }`}
            >
              {t[opt]}
            </button>
          )
        })}
        {onRefreshProofLink ? (
          <button
            type="button"
            disabled={disabled}
            onClick={onRefreshProofLink}
            className="rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-subtle)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)] disabled:opacity-50"
          >
            {t.refresh}
          </button>
        ) : null}
      </div>

      <p className="text-[11px] text-[var(--ls-muted)]">{t.note}</p>
    </section>
  )
}
