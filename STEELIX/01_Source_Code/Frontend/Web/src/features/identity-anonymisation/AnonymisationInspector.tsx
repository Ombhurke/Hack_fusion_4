import React, { useState } from 'react'
import { LockKeyhole, ShieldCheck, X } from 'lucide-react'
import { DEFAULT_ICON_STROKE } from '../../components/icons/iconSizes'
import { IconButton } from '../../components/ui'
import { useLocale } from '../../i18n/localeContextState'
import type { AnonymisedGrievanceProjection, DisclosureAudience } from './types'

interface AnonymisationInspectorProps {
  projection: AnonymisedGrievanceProjection | null
  onAudienceChange?: (audience: DisclosureAudience) => void
  onClose?: () => void
}

export const AnonymisationInspector: React.FC<AnonymisationInspectorProps> = ({
  projection,
  onAudienceChange,
  onClose,
}) => {
  const { t } = useLocale()
  const [selectedAudience, setSelectedAudience] = useState<DisclosureAudience>('PUBLIC')

  const handleAudienceClick = (aud: DisclosureAudience) => {
    setSelectedAudience(aud)
    if (onAudienceChange) {
      onAudienceChange(aud)
    }
  }

  if (!projection) {
    return (
      <div className="rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-4 text-sm text-[var(--ls-muted)]">
        {t('anonymisation.noProjection')}
      </div>
    )
  }

  return (
    <div
      data-testid="anonymisation-inspector"
      className="max-w-xl space-y-4 rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 text-[var(--ls-ink)]"
    >
      <div className="flex items-start justify-between gap-3 border-b border-[var(--ls-divider)] pb-3">
        <div>
          <h3 className="flex items-center gap-2 text-sm font-semibold text-[var(--ls-heading)]">
            <ShieldCheck size={16} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="text-[var(--ls-ink-secondary)]" />
            <span>{t('anonymisation.inspectorTitle')}</span>
          </h3>
          <p className="mt-0.5 text-xs text-[var(--ls-muted)]">{t('anonymisation.inspectorSubtitle')}</p>
        </div>
        {onClose && (
          <IconButton
            label={t('common.close')}
            size="sm"
            icon={<X size={15} strokeWidth={DEFAULT_ICON_STROKE} />}
            onClick={onClose}
          />
        )}
      </div>

      {/* Audience selector tabs */}
      <div className="flex flex-wrap gap-1.5 border-b border-[var(--ls-divider)] pb-2.5">
        {(['PUBLIC', 'OPEN_DATA', 'TRANSPARENCY_REPORT'] as DisclosureAudience[]).map((aud) => (
          <button
            key={aud}
            type="button"
            onClick={() => handleAudienceClick(aud)}
            className={`rounded-[var(--ls-radius-button)] px-3 py-1.5 text-xs font-medium ls-transition-color ${
              selectedAudience === aud
                ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                : 'border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]'
            }`}
          >
            {aud}
          </button>
        ))}
      </div>

      {/* Projection Card */}
      <div className="space-y-3 rounded-[var(--ls-radius-card)] border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-4">
        <div className="flex items-center justify-between gap-2">
          <span className="ls-mono font-medium text-[var(--ls-ink)]">
            {projection.tracking_ref}
          </span>
          <span className="rounded-[var(--ls-radius-badge)] border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-ink-secondary)]">
            {projection.canonical_status}
          </span>
        </div>

        <h4 className="text-sm font-medium text-[var(--ls-heading)]">
          {projection.title}
        </h4>

        <div className="grid grid-cols-2 gap-3 text-xs text-[var(--ls-ink-secondary)]">
          <div>
            <span className="block text-[11px] text-[var(--ls-muted)]">
              {t('anonymisation.categoryLabel')}
            </span>
            <span>{projection.category_name}</span>
          </div>
          <div>
            <span className="block text-[11px] text-[var(--ls-muted)]">
              {t('anonymisation.localityLabel')}
            </span>
            <span>
              {projection.broad_locality}, {projection.broad_taluka}
            </span>
          </div>
          <div>
            <span className="block text-[11px] text-[var(--ls-muted)]">
              {t('anonymisation.reporterPseudonym')}
            </span>
            <span className="font-medium text-[var(--ls-state-success-fg)]">
              {projection.pseudonym_reporter}
            </span>
          </div>
          <div>
            <span className="block text-[11px] text-[var(--ls-muted)]">
              {t('anonymisation.contactMask')}
            </span>
            <span>{projection.masked_contact || t('anonymisation.withheld')}</span>
          </div>
        </div>

        {/* Protection badges */}
        <div className="flex flex-wrap gap-1.5 border-t border-[var(--ls-divider)] pt-2.5">
          {projection.exact_coordinates_withheld && (
            <span className="inline-flex items-center gap-1 rounded-[var(--ls-radius-badge)] border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-state-warning-fg)]">
              <LockKeyhole size={12} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" />
              <span>{t('anonymisation.gpsWithheld')}</span>
            </span>
          )}
          {projection.is_sensitive && (
            <span className="inline-flex items-center gap-1 rounded-[var(--ls-radius-badge)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-state-danger-fg)]">
              <ShieldCheck size={12} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" />
              <span>{t('anonymisation.sensitiveProtected')}</span>
            </span>
          )}
        </div>

        {/* Redacted fields */}
        <div className="pt-1 text-[11px] text-[var(--ls-muted)]">
          <span className="font-medium text-[var(--ls-ink-secondary)]">
            {t('anonymisation.redactedFieldsTitle')}:{' '}
          </span>
          <span className="italic">{projection.redacted_fields.join(', ')}</span>
        </div>
      </div>
    </div>
  )
}
