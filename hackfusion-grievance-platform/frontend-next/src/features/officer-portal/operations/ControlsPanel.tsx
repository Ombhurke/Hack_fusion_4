'use client'
import React, { useCallback, useEffect, useState } from 'react'
import { ConfirmDialog, InlineNotice, Select } from '../../../components/ui'
import { humanize } from './format'
import { changeControl, fetchControls, type ControlList, type ControlRequest, type ControlTarget } from './operationsApi'
import { Empty, Panel, SmallButton } from './parts'

const TARGETS: Record<ControlTarget, string> = { EMAIL: 'Email', WHATSAPP: 'WhatsApp', VOICE: 'Phone calls', AI_JOBS: 'AI jobs' }
const until = (iso: string) => new Date(iso).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })

/** Pauses that always end by themselves. Only a platform administrator can set or lift one. */
export const ControlsPanel: React.FC<{ version: string }> = ({ version }) => {
  const [list, setList] = useState<ControlList | null>(null)
  const [target, setTarget] = useState<ControlTarget>('EMAIL')
  const [minutes, setMinutes] = useState(60)
  const [limit, setLimit] = useState(1)
  const [pending, setPending] = useState<Omit<ControlRequest, 'reason'> | null>(null)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<{ tone: 'success' | 'danger'; text: string } | null>(null)

  const load = useCallback((signal?: AbortSignal) =>
    fetchControls(signal).then(setList).catch((e: unknown) => {
      if (!signal?.aborted) setNotice({ tone: 'danger', text: e instanceof Error ? e.message : 'Controls could not be loaded.' })
    }), [])
  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load, version])

  const jobs = target === 'AI_JOBS'
  const limits = Array.from({ length: Math.max(0, (list?.configured_concurrency ?? 1) - 1) }, (_, i) => i + 1)
  const name = pending ? TARGETS[pending.target] : ''
  const title = !pending ? '' : pending.operation === 'LIFT' ? `End the limit on ${name}` : pending.operation === 'PAUSE_CHANNEL' ? `Pause ${name}` : `Run at most ${pending.concurrency_limit} AI jobs at once`

  return (
    <Panel title="Pauses and limits" note="A pause ends by itself. Waiting messages are kept and no deadline changes.">
      {notice ? <div className="mb-3"><InlineNotice tone={notice.tone} description={notice.text} onDismiss={() => setNotice(null)} /></div> : null}
      {list?.items.length ? (
        <ul className="mb-3 space-y-2">{list.items.map((c) => (
          <li key={c.target} className="flex items-start justify-between gap-3 text-xs">
            <span className="min-w-0"><span className="block font-medium text-[var(--ls-ink)]">{TARGETS[c.target]}: {c.operation === 'PAUSE_CHANNEL' ? 'paused' : `at most ${c.concurrency_limit} at once`} until {until(c.expires_at)}</span><span className="text-[var(--ls-muted)]">{c.reason}</span></span>
            {list.may_change ? <SmallButton onClick={() => setPending({ operation: 'LIFT', target: c.target })}>End now</SmallButton> : null}
          </li>
        ))}</ul>
      ) : <div className="mb-3"><Empty>{list ? 'Nothing is paused.' : 'Controls have not loaded.'}</Empty></div>}
      {list?.may_change ? (
        <div role="group" aria-label="New pause or limit" className="flex flex-wrap items-center gap-2">
          <div className="w-36"><Select aria-label="What to limit" value={target} onChange={(e) => setTarget(e.target.value as ControlTarget)}>{Object.entries(TARGETS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</Select></div>
          {jobs && limits.length ? <div className="w-36"><Select aria-label="Jobs at once" value={limit} onChange={(e) => setLimit(Number(e.target.value))}>{limits.map((n) => <option key={n} value={n}>At most {n}</option>)}</Select></div> : null}
          <div className="w-32"><Select aria-label="Duration" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>{[15, 30, 60, 120, 240].map((m) => <option key={m} value={m}>{m < 60 ? `${m} minutes` : `${m / 60} hour${m > 60 ? 's' : ''}`}</option>)}</Select></div>
          <SmallButton disabled={jobs && !limits.length} title={jobs && !limits.length ? 'Jobs already run one at a time' : undefined}
            onClick={() => setPending({ target, minutes, ...(jobs ? { operation: 'LOWER_CONCURRENCY', concurrency_limit: limit } : { operation: 'PAUSE_CHANNEL' }) })}>{jobs ? 'Lower' : 'Pause'}</SmallButton>
        </div>
      ) : list ? <p className="text-xs text-[var(--ls-muted)]">Only a platform administrator can change this.</p> : null}
      <ConfirmDialog
        key={pending ? `${pending.operation}${pending.target}` : 'none'}
        open={Boolean(pending)} onClose={() => setPending(null)} title={title} loading={busy} requireRationale
        description={pending?.operation === 'LIFT' ? 'The normal setting applies again at once.' : `Lasts ${pending?.minutes} minutes, then the normal setting returns.`}
        confirmLabel={pending?.operation === 'LIFT' ? 'End now' : humanize(pending?.operation ?? '')}
        consequenceText="Your account, the reason and the result are written to the audit log."
        rationalePlaceholder="Do not include names or phone numbers"
        onConfirm={async (reason) => {
          if (!pending) return
          setBusy(true)
          try {
            const { message } = await changeControl({ ...pending, reason: reason.slice(0, 240) })
            setNotice({ tone: 'success', text: pending.operation === 'LIFT' ? message : `${title}: recorded. It ends by itself.` })
          } catch (e) {
            setNotice({ tone: 'danger', text: e instanceof Error ? e.message : 'The request failed.' })
          }
          setPending(null)
          setBusy(false)
          await load()
        }}
      />
    </Panel>
  )
}
