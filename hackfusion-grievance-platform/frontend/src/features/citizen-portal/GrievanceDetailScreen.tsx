import React from 'react'
import { StatusPill } from '../../components/StatusPill'
import type { GrievanceDetail } from '../../types/citizen'

interface GrievanceDetailScreenProps {
  detail: GrievanceDetail | null
  isLoading: boolean
  errorMessage: string | null
  justSubmitted: boolean
  onBack: () => void
  onRetry: () => void
}

export const GrievanceDetailScreen: React.FC<GrievanceDetailScreenProps> = ({
  detail,
  isLoading,
  errorMessage,
  justSubmitted,
  onBack,
  onRetry,
}) => {
  if (isLoading) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-8 text-sm text-slate-600 shadow-xs">
        Loading grievance details...
      </div>
    )
  }

  if (errorMessage || !detail) {
    return (
      <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
        <p role="alert" className="text-sm text-red-900">
          {errorMessage || 'Grievance record could not be loaded.'}
        </p>
        <div className="flex gap-3">
          <button
            type="button"
            onClick={onBack}
            className="rounded-md border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-800"
          >
            Back to My Grievances
          </button>
          <button
            type="button"
            onClick={onRetry}
            className="rounded-md bg-blue-700 px-3.5 py-2 text-xs font-medium text-white"
          >
            Retry
          </button>
        </div>
      </div>
    )
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <button
          type="button"
          onClick={onBack}
          className="text-sm font-medium text-blue-700 hover:underline"
        >
          ← Back to My Grievances
        </button>
      </div>

      {justSubmitted ? (
        <div
          role="status"
          className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-950"
        >
          Your grievance has been submitted. Save tracking reference{' '}
          <span className="font-mono font-semibold">{detail.tracking_ref}</span> for future
          follow-up.
        </div>
      ) : null}

      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 pb-4">
          <div>
            <span className="font-mono text-xs font-medium text-slate-500">
              {detail.tracking_ref}
            </span>
            <h1 className="mt-1 text-xl font-semibold text-slate-900">{detail.title}</h1>
          </div>
          <StatusPill canonicalStatus={detail.canonical_status} label={detail.status_label} />
        </div>

        <div className="mt-5">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Description
          </h2>
          <p className="mt-1.5 whitespace-pre-wrap text-sm leading-relaxed text-slate-800">
            {detail.description}
          </p>
        </div>

        <dl className="mt-6 grid grid-cols-1 gap-4 border-t border-slate-100 pt-5 text-sm sm:grid-cols-2 lg:grid-cols-3">
          <div>
            <dt className="text-xs text-slate-500">Category &amp; subcategory</dt>
            <dd className="mt-0.5 font-medium text-slate-900">
              {detail.category_name} — {detail.subcategory}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-slate-500">Responsible department</dt>
            <dd className="mt-0.5 font-medium text-slate-900">{detail.department_name}</dd>
          </div>
          <div>
            <dt className="text-xs text-slate-500">Taluka &amp; locality</dt>
            <dd className="mt-0.5 font-medium text-slate-900">
              {[detail.taluka_name, detail.locality].filter(Boolean).join(', ')}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-slate-500">Submitted at</dt>
            <dd className="mt-0.5 font-mono text-xs text-slate-900">
              {new Date(detail.created_at).toLocaleString()}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-slate-500">Current status</dt>
            <dd className="mt-0.5 font-medium text-slate-900">{detail.status_label}</dd>
          </div>
          <div>
            <dt className="text-xs text-slate-500">Target SLA</dt>
            <dd className="mt-0.5 text-slate-900">
              {detail.sla_days} working days
              {detail.sla_due_at
                ? ` · Due ${new Date(detail.sla_due_at).toLocaleDateString()}`
                : ''}
            </dd>
          </div>
        </dl>
      </section>

      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
        <h2 className="text-sm font-semibold text-slate-900">Status history</h2>
        <ol className="mt-4 space-y-4 border-l border-slate-200 pl-4">
          {detail.status_history.map((entry) => (
            <li key={entry.id} className="relative">
              <span
                aria-hidden="true"
                className="absolute -left-[21px] top-1.5 h-2 w-2 rounded-full bg-blue-700"
              />
              <p className="font-mono text-xs text-slate-500">
                {new Date(entry.created_at).toLocaleString()}
              </p>
              <p className="mt-0.5 text-sm font-medium text-slate-900">
                {entry.to_status_label}
              </p>
              {entry.safe_note ? (
                <p className="mt-0.5 text-xs text-slate-600">{entry.safe_note}</p>
              ) : null}
            </li>
          ))}
        </ol>
      </section>
    </div>
  )
}
