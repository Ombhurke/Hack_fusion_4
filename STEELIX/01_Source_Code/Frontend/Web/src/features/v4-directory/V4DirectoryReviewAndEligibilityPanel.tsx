import React from 'react';
import type {
  V4EligibleContractorCard,
  V4ExclusionReasonItem,
  V4ManualRoutingNotice,
  V4StagedBatchSummary,
} from './types';

export interface V4DirectoryReviewAndEligibilityPanelProps {
  stagedBatch?: V4StagedBatchSummary | null;
  eligibleCards: V4EligibleContractorCard[];
  exclusions: V4ExclusionReasonItem[];
  manualRoutingTask?: V4ManualRoutingNotice | null;
  canPublishDirectory?: boolean;
  canSelectContractor?: boolean;
  onPublishBatch?: (directoryVersion: string) => void;
  onSelectContractor?: (contractorId: string, contactVersion: string) => void;
}

export const V4DirectoryReviewAndEligibilityPanel: React.FC<
  V4DirectoryReviewAndEligibilityPanelProps
> = ({
  stagedBatch,
  eligibleCards,
  exclusions,
  manualRoutingTask,
  canPublishDirectory = false,
  canSelectContractor = false,
  onPublishBatch,
  onSelectContractor,
}) => {
  return (
    <section
      aria-label="Contractor Directory Review and Eligibility"
      className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 shadow-sm"
    >
      {stagedBatch && (
        <div
          role="region"
          aria-label="Directory Batch Review Diff"
          className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-[var(--ls-heading)]">
                Staged Batch {stagedBatch.directoryVersion} ({stagedBatch.departmentScope})
              </h3>
              <p className="text-xs text-[var(--ls-ink-secondary)]">
                Env: {stagedBatch.environmentScope} • {stagedBatch.validCount}/
                {stagedBatch.rowCount} valid • {stagedBatch.errorCount} error(s)
              </p>
            </div>
            {canPublishDirectory && onPublishBatch && stagedBatch.errorCount === 0 && (
              <button
                type="button"
                onClick={() => onPublishBatch(stagedBatch.directoryVersion)}
                className="rounded bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand)] focus:outline-none focus:ring-2 focus:ring-sky-600"
              >
                Approve &amp; Publish Version
              </button>
            )}
          </div>

          <div className="mt-2 grid gap-2 text-xs text-[var(--ls-ink-secondary)] sm:grid-cols-2">
            <div>Additions: {stagedBatch.diff.additions.length}</div>
            <div>Coverage changes: {stagedBatch.diff.coverageChanges.length}</div>
            <div>Contact changes: {stagedBatch.diff.contactChanges.length}</div>
            <div>Expiring within 30d: {stagedBatch.diff.expiringSoon.length}</div>
          </div>

          {stagedBatch.diff.missingRows.length > 0 && (
            <p role="alert" className="mt-2 text-xs font-medium text-[var(--ls-state-warning-fg)]">
              {stagedBatch.diff.missingRows.length} missing row(s) require explicit custodian
              decision before publishing.
            </p>
          )}

          {stagedBatch.sharedEmailWarnings.length > 0 && (
            <ul className="mt-2 list-disc pl-5 text-xs text-[var(--ls-state-warning-fg)]">
              {stagedBatch.sharedEmailWarnings.map((warn) => (
                <li key={warn}>{warn}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      {manualRoutingTask && (
        <div
          role="status"
          className="rounded-md border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-3 text-xs text-[var(--ls-state-warning-fg)]"
        >
          <p className="font-semibold">
            Manual Routing Task Opened ({manualRoutingTask.taskId}): {manualRoutingTask.reasonCode}
          </p>
          <p className="mt-0.5">{manualRoutingTask.reasonDetail}</p>
        </div>
      )}

      <div role="region" aria-label="Eligible Contractor Cards" className="space-y-2">
        <h3 className="text-sm font-semibold text-[var(--ls-heading)]">
          Eligible Teams ({eligibleCards.length})
        </h3>
        {eligibleCards.length === 0 ? (
          <p className="text-xs text-[var(--ls-ink-secondary)]">No eligible contractor teams matched current scope.</p>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {eligibleCards.map((card) => (
              <article
                key={`${card.contractorId}-${card.contractId}`}
                className="rounded-md border border-[var(--ls-border)] p-3"
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <p className="text-sm font-semibold text-[var(--ls-heading)]">
                      {card.fieldTeam} ({card.contractorId})
                    </p>
                    <p className="text-xs text-[var(--ls-ink-secondary)]">
                      {card.fullName} • {card.designation}
                    </p>
                  </div>
                  <span
                    className={`rounded border px-2 py-0.5 text-[11px] font-medium ${
                      card.isInternalCrew
                        ? 'border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] text-[var(--ls-state-info-fg)]'
                        : 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
                    }`}
                  >
                    {card.isInternalCrew ? 'Municipal Crew' : 'Contracted'}
                  </span>
                </div>

                <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-xs text-[var(--ls-ink-secondary)]">
                  <div>
                    <dt className="inline font-medium">Contract expires:</dt>{' '}
                    <dd className="inline">{card.validTo}</dd>
                  </div>
                  <div>
                    <dt className="inline font-medium">Spare slots:</dt>{' '}
                    <dd className="inline">
                      {card.spareCapacity != null ? card.spareCapacity : 'Unknown (hold)'}
                    </dd>
                  </div>
                  <div>
                    <dt className="inline font-medium">Equipment:</dt>{' '}
                    <dd className="inline">{card.equipment}</dd>
                  </div>
                  <div>
                    <dt className="inline font-medium">Authority:</dt>{' '}
                    <dd className="inline">{card.authorityRef}</dd>
                  </div>
                  <div className="col-span-2">
                    <dt className="inline font-medium">Contact (masked):</dt>{' '}
                    <dd className="inline">
                      {card.maskedEmail} ({card.contactVersion})
                    </dd>
                  </div>
                </dl>

                {canSelectContractor && onSelectContractor && (
                  <button
                    type="button"
                    onClick={() => onSelectContractor(card.contractorId, card.contactVersion)}
                    className="mt-2 rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] focus:outline-none focus:ring-2 focus:ring-sky-600"
                  >
                    Select {card.contractorId}
                  </button>
                )}
              </article>
            ))}
          </div>
        )}
      </div>

      {exclusions.length > 0 && (
        <div role="region" aria-label="Excluded Contractors and Reasons" className="space-y-1.5">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-[var(--ls-ink-secondary)]">
            Exclusions ({exclusions.length})
          </h4>
          <ul className="space-y-1 text-xs text-[var(--ls-ink-secondary)]">
            {exclusions.map((ex) => (
              <li
                key={`${ex.contractorId}-${ex.contractId}`}
                className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2.5 py-1"
              >
                <span className="font-medium">{ex.contractorId}</span> ({ex.directoryVersion}):{' '}
                {ex.reasonCodes.join(', ')}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
};
