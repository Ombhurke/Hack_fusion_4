import React from 'react'
import { StatusPill } from '../../components/StatusPill'
import type { GrievanceFilterGroup, GrievanceListResponse } from '../../types/citizen'

interface MyGrievancesScreenProps {
  data: GrievanceListResponse | null
  activeFilter: GrievanceFilterGroup
  isLoading: boolean
  errorMessage: string | null
  onChangeFilter: (filter: GrievanceFilterGroup) => void
  onRetry: () => void
  onOpenDetail: (refOrId: string) => void
  onRaiseNew: () => void
}

const FILTER_TABS: { id: GrievanceFilterGroup; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'under_review', label: 'Submitted / Under Review' },
  { id: 'in_progress', label: 'In Progress' },
  { id: 'resolved', label: 'Resolved' },
  { id: 'closed', label: 'Closed' },
]

export const MyGrievancesScreen: React.FC<MyGrievancesScreenProps> = ({
  data,
  activeFilter,
  isLoading,
  errorMessage,
  onChangeFilter,
  onRetry,
  onOpenDetail,
  onRaiseNew,
}) => {
  const items = data?.items ?? []

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">My grievances</h1>
          <p className="mt-1 text-sm text-slate-600">
            All grievances submitted from your verified citizen account.
          </p>
        </div>
        <button
          type="button"
          onClick={onRaiseNew}
          className="rounded-md bg-blue-700 px-4 py-2 text-sm font-medium text-white hover:bg-blue-800"
        >
          New Grievance
        </button>
      </div>

      <div
        role="tablist"
        aria-label="Filter grievances by status"
        className="flex flex-wrap gap-2"
      >
        {FILTER_TABS.map((tab) => {
          const active = activeFilter === tab.id
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => onChangeFilter(tab.id)}
              className={`rounded-md border px-3 py-1.5 text-xs font-medium transition-colors ${
                active
                  ? 'border-blue-700 bg-blue-700 text-white'
                  : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
              }`}
            >
              {tab.label}
            </button>
          )
        })}
      </div>

      {errorMessage ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-900"
        >
          <span>{errorMessage}</span>
          <button
            type="button"
            onClick={onRetry}
            className="rounded border border-red-300 bg-white px-3 py-1 text-xs font-medium text-red-900"
          >
            Retry
          </button>
        </div>
      ) : null}

      <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
        {isLoading ? (
          <p className="px-5 py-8 text-sm text-slate-600">Loading your grievances...</p>
        ) : items.length === 0 ? (
          <div className="px-5 py-10 text-center">
            <p className="text-sm font-medium text-slate-900">
              {activeFilter === 'all'
                ? 'No grievances registered yet'
                : 'No grievances match the selected filter'}
            </p>
            <p className="mt-1 text-sm text-slate-600">
              {activeFilter === 'all'
                ? 'Create your first grievance to begin tracking its redressal.'
                : 'Select another status filter to view your other records.'}
            </p>
          </div>
        ) : (
          <ul className="divide-y divide-slate-100">
            {items.map((item) => (
              <li
                key={item.id}
                className="flex flex-wrap items-center justify-between gap-4 px-5 py-4"
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-medium text-slate-600">
                      {item.tracking_ref}
                    </span>
                    <StatusPill
                      canonicalStatus={item.canonical_status}
                      label={item.status_label}
                    />
                  </div>
                  <p className="mt-1 text-sm font-medium text-slate-900">{item.title}</p>
                  <p className="mt-0.5 text-xs text-slate-600">
                    {item.category_name} · Submitted{' '}
                    {new Date(item.created_at).toLocaleDateString()}
                    {item.updated_at !== item.created_at
                      ? ` · Updated ${new Date(item.updated_at).toLocaleDateString()}`
                      : ''}
                  </p>
                </div>

                <button
                  type="button"
                  onClick={() => onOpenDetail(item.tracking_ref)}
                  className="rounded-md border border-slate-200 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50"
                >
                  Open details
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}
