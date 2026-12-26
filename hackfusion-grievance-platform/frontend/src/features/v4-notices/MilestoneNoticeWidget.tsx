/** B04 milestone notification receipt widget keeping sent and delivered distinct. */

export interface NoticeReceiptItemView {
  actionId: string
  channel: 'in_app' | 'email' | 'sms' | 'webhook_disabled'
  receiptStatus: 'queued' | 'sent' | 'delivered' | 'failed' | 'uncertain' | 'suppressed'
  templateRevision: string
  recordedAtIso: string
  deliveredAtIso?: string | null
  errorClass?: string | null
  previewMessage: string
}

export interface MilestoneNoticeWidgetProps {
  receipts: readonly NoticeReceiptItemView[]
  manualFallbackNote?: string | null
}

export function MilestoneNoticeWidget({
  receipts,
  manualFallbackNote,
}: MilestoneNoticeWidgetProps) {
  return (
    <section
      aria-label="Notification delivery receipts"
      className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-900"
    >
      <header className="flex items-center justify-between border-b border-slate-200 pb-2">
        <h3 className="text-sm font-medium text-slate-900">Notification receipts</h3>
        <span className="text-xs text-slate-500">{receipts.length} recorded</span>
      </header>

      {receipts.length === 0 ? (
        <p className="text-xs text-slate-600">No milestone notices emitted yet.</p>
      ) : (
        <ul className="space-y-2 text-xs">
          {receipts.map((r) => (
            <li key={r.actionId} className="space-y-1 rounded border border-slate-200 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium text-slate-900">{r.channel}</span>
                <span className="rounded border border-slate-300 px-1.5 py-0.5 text-[11px] text-slate-700">
                  {r.receiptStatus}
                </span>
              </div>
              <p className="text-slate-700">{r.previewMessage}</p>
              <p className="font-mono text-[11px] text-slate-500">
                {r.templateRevision} · {r.recordedAtIso}
                {r.deliveredAtIso ? ` · delivered ${r.deliveredAtIso}` : ''}
                {r.errorClass ? ` · ${r.errorClass}` : ''}
              </p>
            </li>
          ))}
        </ul>
      )}

      {manualFallbackNote ? (
        <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-950">
          {manualFallbackNote}
        </p>
      ) : null}
    </section>
  )
}
