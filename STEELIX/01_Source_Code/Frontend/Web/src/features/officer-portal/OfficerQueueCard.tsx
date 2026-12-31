import React from 'react'
import {
  ArrowRight,
  Building2,
  Clock3,
  EyeOff,
  Flag,
  MapPin,
  ShieldAlert,
  Tags,
  UserRoundCheck,
} from 'lucide-react'
import { DEFAULT_ICON_STROKE } from '../../components/icons/iconSizes'
import { StatusPill } from '../../components/StatusPill'
import { Button } from '../../components/ui/Button'
import { resolveCategoryLabel, resolveSubcategoryLabel } from '../../i18n/controlledCatalog'
import { translateCanonicalStatus, translatePriorityLevel } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
import type { PriorityLevel } from '../../types/citizen'
import type { OfficerQueueCaseCardItem } from '../../types/officer'

export interface OfficerQueueCardItemWithOps extends OfficerQueueCaseCardItem {
  identity_hiding?: boolean
  sla_risk_level?: string | null
  policy_rule_code?: string | null
  policy_review_reason?: string | null
  ai_confidence?: number | null
  ai_sentiment?: string | null
}

export interface OfficerQueueCardProps {
  item: OfficerQueueCardItemWithOps
  onOpenCase: (item: OfficerQueueCaseCardItem) => void
  headingLevel?: 2 | 3
}

function priorityClasses(priority: PriorityLevel | null): string {
  if (priority === 'CRITICAL') {
    return 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
  }
  if (priority === 'HIGH') {
    return 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]'
  }
  if (priority === 'MEDIUM') {
    return 'border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] text-[var(--ls-state-info-fg)]'
  }
  return 'border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)]'
}

export const OfficerQueueCard: React.FC<OfficerQueueCardProps> = ({
  item,
  onOpenCase,
  headingLevel = 2,
}) => {
  const { t, tDynamic, nativeLanguage, formatDate } = useLocale()
  const statusLabel = translateCanonicalStatus(
    tDynamic,
    item.canonical_status,
    item.status_label,
  )
  const categoryDisplay = resolveCategoryLabel(item.category_id, item.category_name, nativeLanguage)
  const subcategoryDisplay = resolveSubcategoryLabel(
    item.category_id,
    item.subcategory,
    nativeLanguage,
  )
  const riskLevel = item.sla_risk_level || item.ai_risk_level

  return (
    <li className="rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 ls-transition-surface hover:border-[var(--ls-border-strong)]">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span
              translate="no"
              className="notranslate ls-mono font-medium text-[var(--ls-heading)]"
            >
              {item.tracking_ref}
            </span>
            <StatusPill canonicalStatus={item.canonical_status} label={statusLabel} />
            <span
              className={`inline-flex items-center gap-1 rounded-[var(--ls-radius-badge)] border px-2 py-0.5 text-xs font-medium ${priorityClasses(item.priority)}`}
            >
              <Flag size={11} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
              <span>
                {item.priority
                  ? translatePriorityLevel(tDynamic, item.priority)
                  : t('officerQueue.priorityMissing')}
              </span>
            </span>
            {item.is_sensitive ? (
              <span className="inline-flex items-center gap-1 rounded-[var(--ls-radius-badge)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-2 py-0.5 text-xs font-medium text-[var(--ls-state-danger-fg)]">
                <ShieldAlert size={11} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
                <span>{t('officerQueue.sensitiveBadge')}</span>
              </span>
            ) : null}
            {item.identity_hiding ? (
              <span className="inline-flex items-center gap-1 rounded-[var(--ls-radius-badge)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-2 py-0.5 text-xs font-medium text-[var(--ls-state-danger-fg)]">
                <EyeOff size={11} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
                <span>Identity Hidden</span>
              </span>
            ) : null}
            {riskLevel ? (
              <span
                title={item.ai_recommendation_reason || 'Statistical/operational SLA urgency indicator'}
                className={`inline-flex items-center gap-1 rounded-[var(--ls-radius-badge)] border px-2 py-0.5 text-xs font-medium ${
                  riskLevel === 'OVERDUE'
                    ? 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
                    : riskLevel === 'AT_RISK' || riskLevel === 'APPROACHING'
                      ? 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]'
                      : 'border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)]'
                }`}
              >
                <Clock3 size={11} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
                <span>SLA: {riskLevel}</span>
              </span>
            ) : null}
            {item.recommended_priority && item.recommended_priority !== item.priority ? (
              <span
                title={item.ai_recommendation_reason || 'AI priority recommendation differs from current priority'}
                className="inline-flex items-center rounded-[var(--ls-radius-badge)] border border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] px-2 py-0.5 text-xs font-medium text-[var(--ls-state-info-fg)]"
              >
                AI Rec: {item.recommended_priority}
              </span>
            ) : null}
            {typeof item.ai_confidence === 'number' && Number.isFinite(item.ai_confidence) ? (
              <span className="inline-flex items-center rounded-[var(--ls-radius-badge)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2 py-0.5 ls-mono text-[11px] font-medium text-[var(--ls-ink-secondary)]">
                AI Conf: {Math.round(item.ai_confidence * 100)}%
              </span>
            ) : null}
            {item.ai_sentiment ? (
              <span className="inline-flex items-center rounded-[var(--ls-radius-badge)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-ink-secondary)]">
                Sentiment: {item.ai_sentiment}
              </span>
            ) : null}
            {item.policy_rule_code ? (
              <span className="inline-flex items-center rounded-[var(--ls-radius-badge)] border border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] px-2 py-0.5 ls-mono text-[11px] font-medium text-[var(--ls-state-info-fg)]">
                {item.policy_rule_code}
              </span>
            ) : null}
          </div>

          {headingLevel === 3 ? (
            <h3 translate="no" className="notranslate mt-2.5 text-sm font-medium text-[var(--ls-heading)]">
              {item.title}
            </h3>
          ) : (
            <h2 translate="no" className="notranslate mt-2.5 text-sm font-medium text-[var(--ls-heading)]">
              {item.title}
            </h2>
          )}
          <p
            translate="no"
            className="notranslate mt-1 line-clamp-2 text-xs leading-relaxed text-[var(--ls-muted)]"
          >
            {item.public_summary}
          </p>
        </div>

        <Button
          size="sm"
          variant="primary"
          trailingIcon={<ArrowRight size={13} strokeWidth={DEFAULT_ICON_STROKE} />}
          onClick={() => onOpenCase(item)}
        >
          {t('officerQueue.openCase')}
        </Button>
      </div>

      <dl className="mt-4 grid grid-cols-1 gap-3 border-t border-[var(--ls-divider)] pt-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
        <div>
          <dt className="flex items-center gap-1 text-[var(--ls-muted)]">
            <Tags size={12} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" />
            <span>{t('officerQueue.categoryLabel')}</span>
          </dt>
          <dd translate="no" className="notranslate mt-0.5 font-medium text-[var(--ls-ink)]">
            {categoryDisplay} — {subcategoryDisplay}
          </dd>
        </div>

        <div>
          <dt className="flex items-center gap-1 text-[var(--ls-muted)]">
            <Building2 size={12} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" />
            <span>{t('officerQueue.departmentLabel')}</span>
          </dt>
          <dd translate="no" className="notranslate mt-0.5 font-medium text-[var(--ls-ink)]">
            {item.department_name}
          </dd>
        </div>

        <div>
          <dt className="flex items-center gap-1 text-[var(--ls-muted)]">
            <MapPin size={12} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" />
            <span>{t('officerQueue.jurisdictionLabel')}</span>
          </dt>
          <dd translate="no" className="notranslate mt-0.5 font-medium text-[var(--ls-ink)]">
            {[item.taluka_name, item.locality].filter(Boolean).join(', ')}
          </dd>
        </div>

        <div>
          <dt className="flex items-center gap-1 text-[var(--ls-muted)]">
            <UserRoundCheck size={12} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" />
            <span>{t('officerQueue.assignmentLabel')}</span>
          </dt>
          <dd className="mt-0.5 font-medium text-[var(--ls-ink)]">
            {item.assigned_officer_id === null
              ? t('officerQueue.unassignedBadge')
              : item.is_assigned_to_me
                ? t('officerQueue.assignedToYou')
                : t('officerQueue.assignedOfficer')}
          </dd>
        </div>
      </dl>

      <div className="mt-3 flex flex-wrap items-center gap-4 border-t border-[var(--ls-divider)] pt-3 ls-mono text-[11px] text-[var(--ls-muted)]">
        <span>{t('officerQueue.submittedOn', { date: formatDate(item.created_at) })}</span>
        <span>{t('officerQueue.updatedOn', { date: formatDate(item.updated_at) })}</span>
        <span>
          {item.sla_due_at
            ? t('officerQueue.slaDueOn', { date: formatDate(item.sla_due_at) })
            : t('officerQueue.slaMissing')}
        </span>
      </div>
    </li>
  )
}
