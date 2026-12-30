'use client'
/** B02 reusable private proof package viewer (quiet neutral craft, 4px grid). */

export interface ProofEvidenceItemView {
  evidenceId: string
  filename: string
  verifiedMimeType: string
  uploadState: 'STAGED' | 'FINALIZED' | 'QUARANTINED'
  sourceRole: string
  receivedAtIso: string
  flaggedReuse: boolean
  reuseReason?: string | null
  quarantineReason?: string | null
}

export interface ProofPackageViewerProps {
  packageId: string
  version: number
  caseId: string
  consultationDueIso?: string | null
  items: readonly ProofEvidenceItemView[]
  onRefreshSignedLink?: (evidenceId: string) => void
  readOnly?: boolean
}

export function ProofPackageViewer({
  packageId,
  version,
  caseId,
  consultationDueIso,
  items,
  onRefreshSignedLink,
  readOnly = false,
}: ProofPackageViewerProps) {
  return (
    <section
      aria-label="Private proof package"
      className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-900"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2">
        <div>
          <h3 className="text-sm font-medium text-slate-900">Proof package</h3>
          <p className="font-mono text-xs text-slate-500">
            {packageId} · v{version} · {caseId}
          </p>
        </div>
        {consultationDueIso ? (
          <span className="text-xs text-slate-600">
            Link refresh keeps due date: {consultationDueIso}
          </span>
        ) : null}
      </header>

      {items.length === 0 ? (
        <p className="rounded border border-dashed border-slate-300 p-3 text-xs text-slate-600">
          No proof files attached yet. Where policy allows non-photo verification (such as supply
          or pressure checks), authorized inspection records or citizen confirmation may be evaluated.
        </p>
      ) : (
        <ul className="space-y-2">
          {items.map((item) => (
            <li
              key={item.evidenceId}
              className="flex flex-wrap items-center justify-between gap-3 rounded border border-slate-200 p-3 text-xs"
            >
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="truncate font-medium text-slate-900">{item.filename}</span>
                  <span className="rounded border border-slate-300 px-1.5 py-0.5 text-[11px] text-slate-600">
                    {item.uploadState}
                  </span>
                  {item.flaggedReuse ? (
                    <span className="rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-[11px] font-medium text-amber-900">
                      Reuse flagged
                    </span>
                  ) : null}
                </div>
                <p className="text-slate-500">
                  {item.verifiedMimeType} · {item.sourceRole} · {item.receivedAtIso}
                </p>
                {item.reuseReason ? <p className="text-amber-800">{item.reuseReason}</p> : null}
                {item.quarantineReason ? (
                  <p className="text-red-700">{item.quarantineReason}</p>
                ) : null}
              </div>

              {!readOnly && item.uploadState === 'FINALIZED' && onRefreshSignedLink ? (
                <button
                  type="button"
                  onClick={() => onRefreshSignedLink(item.evidenceId)}
                  className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-800 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-[#24586D]"
                >
                  Refresh link
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
