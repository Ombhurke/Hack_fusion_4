/** B03 evidence assessment checklist rendering supported/missing/disputed facts honestly. */

export interface ProofAssessmentChecklistProps {
  verdict:
    | 'sufficient'
    | 'insufficient'
    | 'contradictory'
    | 'unavailable'
    | 'human_inspection_required'
  rubricVersion: string
  modelVersion?: string | null
  promptVersion?: string | null
  metadataOnlyCheck?: boolean
  supportedFacts: readonly string[]
  missingFacts: readonly string[]
  disputedFacts: readonly string[]
  requiredNextCheck?: string | null
}

const VERDICT_LABEL: Record<ProofAssessmentChecklistProps['verdict'], string> = {
  sufficient: 'Sufficient for consultation',
  insufficient: 'Insufficient proof',
  contradictory: 'Contradictory evidence',
  unavailable: 'Assessor unavailable',
  human_inspection_required: 'Human inspection required',
}

export function ProofAssessmentChecklist({
  verdict,
  rubricVersion,
  modelVersion,
  promptVersion,
  metadataOnlyCheck = false,
  supportedFacts,
  missingFacts,
  disputedFacts,
  requiredNextCheck,
}: ProofAssessmentChecklistProps) {
  return (
    <section
      aria-label="Evidence rubric assessment"
      className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-900"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2">
        <div className="space-y-0.5">
          <h3 className="text-sm font-medium text-slate-900">Evidence assessment</h3>
          <p className="font-mono text-[11px] text-slate-500">
            Rubric {rubricVersion}
            {modelVersion ? ` · Model ${modelVersion}` : ''}
            {promptVersion ? ` · Prompt ${promptVersion}` : ''}
          </p>
        </div>
        <span className="rounded border border-slate-300 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-800">
          {VERDICT_LABEL[verdict]}
        </span>
      </header>

      {metadataOnlyCheck ? (
        <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-950">
          Metadata-only check. Physical repair and operational continuity are not certified.
        </p>
      ) : null}

      <div className="grid grid-cols-1 gap-3 md:grid-cols-3 text-xs">
        <div>
          <h4 className="mb-1 font-medium text-slate-800">Supported ({supportedFacts.length})</h4>
          <ul className="space-y-1 text-slate-600">
            {supportedFacts.length === 0 ? <li>None yet</li> : supportedFacts.map((f) => <li key={f}>{f}</li>)}
          </ul>
        </div>
        <div>
          <h4 className="mb-1 font-medium text-slate-800">Missing ({missingFacts.length})</h4>
          <ul className="space-y-1 text-slate-600">
            {missingFacts.length === 0 ? <li>None</li> : missingFacts.map((f) => <li key={f}>{f}</li>)}
          </ul>
        </div>
        <div>
          <h4 className="mb-1 font-medium text-slate-800">Disputed ({disputedFacts.length})</h4>
          <ul className="space-y-1 text-amber-800">
            {disputedFacts.length === 0 ? <li className="text-slate-600">None</li> : disputedFacts.map((f) => <li key={f}>{f}</li>)}
          </ul>
        </div>
      </div>

      {requiredNextCheck ? (
        <p className="border-t border-slate-200 pt-2 text-xs text-slate-700">
          Next required check: {requiredNextCheck}
        </p>
      ) : null}
      <p className="text-[11px] text-slate-500">
        Evidence assessment never confirms citizen satisfaction on its own.
      </p>
    </section>
  )
}
