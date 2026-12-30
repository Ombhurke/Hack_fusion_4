'use client'
import React, { useEffect, useState } from 'react'
import { StatusBadge } from '../../components/ui'
import { fetchContractorDetail, type ContractorDetailResponse } from './workOrdersApi'

interface ContractorDetailDrawerProps {
  contractorId: string | null
  onClose: () => void
}

export const ContractorDetailDrawer: React.FC<ContractorDetailDrawerProps> = ({
  contractorId,
  onClose,
}) => {
  const [data, setData] = useState<ContractorDetailResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!contractorId) return
    let active = true
    setLoading(true)
    setError(null)
    void fetchContractorDetail(contractorId)
      .then((res) => {
        if (active) setData(res)
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : 'Unable to load contractor.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [contractorId])

  if (!contractorId) return null

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Contractor Details & Assignment History"
      className="fixed inset-0 z-50 flex justify-end bg-slate-900/40"
    >
      <div className="h-full w-full max-w-xl overflow-y-auto bg-white p-6 shadow-xl space-y-4">
        <div className="flex items-start justify-between border-b border-slate-200 pb-3">
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              {data?.contractor.full_name ?? 'Contractor Profile'}
            </h2>
            <p className="text-xs text-slate-600">
              {data?.contractor.organization_name ?? data?.contractor.department_name ?? ''}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Close
          </button>
        </div>

        {loading ? <p className="text-xs text-slate-600">Loading contractor profile...</p> : null}
        {error ? (
          <div role="alert" className="rounded border border-red-200 bg-red-50 p-3 text-xs text-red-900">
            {error}
          </div>
        ) : null}

        {data ? (
          <div className="space-y-4 text-xs">
            <div className="flex flex-wrap gap-2">
              <StatusBadge
                label={data.contractor.verification_status ?? 'VERIFIED'}
                tone={data.contractor.verification_status === 'VERIFIED' ? 'success' : 'warning'}
              />
              <StatusBadge
                label={data.contractor.is_active ? data.contractor.availability_status : 'INACTIVE'}
                tone={data.contractor.is_active ? 'info' : 'danger'}
              />
            </div>

            <div className="grid grid-cols-2 gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
              <div>
                <span className="font-medium text-slate-700">Email:</span>{' '}
                {data.contractor.email ?? 'Unavailable'}
              </div>
              <div>
                <span className="font-medium text-slate-700">Phone:</span>{' '}
                {data.contractor.whatsapp_phone ?? 'Unavailable'}
              </div>
              <div>
                <span className="font-medium text-slate-700">Field Team:</span>{' '}
                {data.contractor.field_team ?? '—'}
              </div>
              <div>
                <span className="font-medium text-slate-700">Zone / Ward:</span>{' '}
                {data.contractor.zone_or_ward ?? '—'}
              </div>
              <div>
                <span className="font-medium text-slate-700">Service Areas:</span>{' '}
                {(data.contractor.service_areas ?? []).join(', ') || 'None specified'}
              </div>
              <div>
                <span className="font-medium text-slate-700">Base Coordinates:</span>{' '}
                {data.contractor.base_latitude != null && data.contractor.base_longitude != null
                  ? `${data.contractor.base_latitude.toFixed(4)}, ${data.contractor.base_longitude.toFixed(4)} (${data.contractor.service_radius_km ?? '—'} km radius)`
                  : 'Unavailable'}
              </div>
            </div>

            <div>
              <h3 className="mb-1.5 font-semibold text-slate-900">Performance Summary</h3>
              {data.performance && data.performance.data_status === 'SUFFICIENT_DATA' ? (
                <div className="grid grid-cols-3 gap-2 rounded border border-slate-200 p-3">
                  <div>Total Assigned: {data.performance.total_assigned}</div>
                  <div>Completed: {data.performance.completed_count}</div>
                  <div>
                    Reliability:{' '}
                    {data.performance.reliability_score != null
                      ? `${data.performance.reliability_score}/100`
                      : 'Insufficient'}
                  </div>
                </div>
              ) : (
                <p className="rounded border border-slate-200 bg-slate-50 p-2.5 text-slate-600">
                  Insufficient historical outcomes to compute a reliability rating.
                </p>
              )}
            </div>

            <div>
              <h3 className="mb-2 font-semibold text-slate-900">
                Work Order &amp; Assignment History ({data.recent_work_orders.length})
              </h3>
              {data.recent_work_orders.length === 0 ? (
                <p className="rounded border border-slate-200 bg-slate-50 p-3 text-slate-600">
                  No work order history recorded yet for this contractor.
                </p>
              ) : (
                <ul className="space-y-2">
                  {data.recent_work_orders.map((wo) => (
                    <li
                      key={wo.work_order_id}
                      className="rounded border border-slate-200 p-2.5 flex items-center justify-between gap-2"
                    >
                      <div>
                        <span className="font-mono font-semibold text-[#24586D]">
                          {wo.work_order_number}
                        </span>{' '}
                        <span className="text-slate-600">({wo.tracking_ref})</span>
                        <div className="text-slate-800">{wo.title}</div>
                      </div>
                      <StatusBadge label={wo.status} tone="info" />
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        ) : null}
      </div>
    </div>
  )
}
