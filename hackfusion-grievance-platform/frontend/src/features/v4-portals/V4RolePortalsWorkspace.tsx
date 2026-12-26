/**
 * B09 real case-scoped v4 portal host for authenticated Citizen/Officer/Supervisor/Admin hosts.
 *
 * Security invariants:
 * - Zero hardcoded LS-SIM fixtures or fake activity.
 * - Zero client-side role toggle buttons: identity & role come strictly from server auth.
 * - Clears previous case immediately when switching cases or accounts.
 * - Renders honest unavailable/forbidden/stale/failed states when backend APIs are absent.
 */

import { CitizenConsultationCard, type ConsultationLocale } from '../v4-consultation'
import { ProofPackageViewer } from '../v4-proof'
import {
  type ServerVerifiedV4Role,
  useV4CaseWorkspace,
} from './useV4CaseWorkspace'

export interface V4CaseWorkspaceHostProps {
  caseId: string | null
  accountId: string | null
  serverRole: ServerVerifiedV4Role | null
  authToken: string | null
  locale?: ConsultationLocale
  apiBaseUrl?: string
}

export function V4CaseWorkspaceHost({
  caseId,
  accountId,
  serverRole,
  authToken,
  locale = 'en',
  apiBaseUrl,
}: V4CaseWorkspaceHostProps) {
  const ws = useV4CaseWorkspace({
    caseId,
    accountId,
    serverRole,
    authToken,
    apiBaseUrl,
  })

  if (ws.status === 'loading') {
    return (
      <section aria-label="Case v4 workflow" className="rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-600">
        Loading case packet…
      </section>
    )
  }

  if (ws.status === 'empty') {
    return (
      <section aria-label="Case v4 workflow" className="rounded-lg border border-dashed border-slate-300 bg-white p-4 text-sm text-slate-600">
        {ws.errorMessage ?? 'No case selected.'}
      </section>
    )
  }

  if (ws.status === 'forbidden' || ws.status === 'failed' || ws.status === 'stale') {
    return (
      <section
        role="alert"
        aria-label="Case v4 workflow error"
        className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-900"
      >
        <p className="font-medium">
          {ws.status === 'forbidden'
            ? 'Access denied'
            : ws.status === 'stale'
              ? 'Packet stale — refresh required'
              : 'Unable to load case packet'}
        </p>
        <p className="mt-1 text-xs">{ws.errorMessage}</p>
      </section>
    )
  }

  if (ws.status === 'unavailable') {
    return (
      <section
        role="status"
        aria-label="Case v4 workflow unavailable"
        className="rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950"
      >
        <p className="font-medium">v4 workflow endpoint unavailable</p>
        <p className="mt-1 text-xs">
          {ws.errorMessage ?? 'Backend integration is disabled until registered by Developer A.'}
        </p>
      </section>
    )
  }

  const data = ws.data
  if (!data) return null

  return (
    <section
      aria-label="Case v4 workflow"
      className="space-y-4 rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-900"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2">
        <div>
          <h2 className="text-sm font-medium text-slate-900">{data.trackingRef}</h2>
          <p className="font-mono text-[11px] text-slate-500">
            e{data.epoch} · r{data.revision} · Role: {data.role}
          </p>
        </div>
        <span className="rounded border border-slate-300 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-800">
          {data.officialStatus}
        </span>
      </header>

      <dl className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
        <div>
          <dt className="text-slate-500">Owner</dt>
          <dd>{data.ownerLabel ?? 'Unassigned'}</dd>
        </div>
        <div>
          <dt className="text-slate-500">Official SLA deadline</dt>
          <dd className="font-mono">{data.slaDueIso ?? 'Not set'}</dd>
        </div>
        <div className="sm:col-span-2">
          <dt className="text-slate-500">Blocker</dt>
          <dd className="text-amber-900">{data.blockerSummary ?? 'None recorded'}</dd>
        </div>
        <div className="sm:col-span-2">
          <dt className="text-slate-500">Next permitted action</dt>
          <dd>{data.nextPermittedAction ?? 'Awaiting server assessment'}</dd>
        </div>
      </dl>

      {data.consultation && data.role === 'citizen' ? (
        <CitizenConsultationCard
          trackingRef={data.trackingRef}
          cycleId={data.consultation.cycleId}
          evidenceVersion={data.consultation.evidenceVersion}
          locale={locale}
          officialSlaDueIso={data.consultation.officialSlaDueIso}
          acknowledgementDueIso={data.consultation.acknowledgementDueIso}
          committedCompletionIso={data.consultation.committedCompletionIso}
          citizenDueIso={data.consultation.citizenDueIso}
          disabled
        />
      ) : null}

      {data.proofPackage ? (
        <ProofPackageViewer
          packageId={data.proofPackage.packageId}
          version={data.proofPackage.version}
          caseId={data.caseId}
          consultationDueIso={data.proofPackage.consultationDueIso ?? null}
          items={[]}
          readOnly
        />
      ) : null}
    </section>
  )
}
