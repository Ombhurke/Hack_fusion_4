'use client'
import React, { useCallback, useEffect, useState } from 'react'
import { Button, ConfirmDialog, InlineNotice, Select, StatusBadge, type BadgeTone } from '../../../components/ui'
import { humanize } from './format'
import {
  createProposal, decideProposal, fetchProposals, LIMIT_BOUNDS,
  type ConfigChanges, type ConfigEmployee, type ConfigProposal, type LimitName, type ProposalList,
} from './operationsApi'
import { Age, Empty, Panel, SmallButton } from './parts'

const TONE: Record<ConfigProposal['status'], BadgeTone> = { PENDING: 'warning', APPROVED: 'success', REJECTED: 'neutral', FAILED: 'danger', ROLLED_BACK: 'neutral' }
type Decision = 'approve' | 'reject' | 'rollback'
const DECISIONS: Record<Decision, [string, string]> = {
  approve: ['Approve and publish', 'Publishes a new version of this AI employee with only these changes.'],
  reject: ['Reject', 'Closes the proposal. Nothing changes.'],
  rollback: ['Roll back', 'Publishes the settings of the earlier version again. It is refused if a newer version is live.'],
}
const field = 'w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs text-[var(--ls-ink)]'

const ProposalForm: React.FC<{ employee: ConfigEmployee; busy: boolean; onSend: (changes: ConfigChanges, reason: string) => void }> = ({ employee: e, busy, onSend }) => {
  const [model, setModel] = useState(e.model_name)
  const [instructions, setInstructions] = useState(e.instructions)
  const [limits, setLimits] = useState<Partial<Record<LimitName, string>>>({})
  const [removed, setRemoved] = useState<string[]>([])
  const [reason, setReason] = useState('')
  const names = Object.keys(LIMIT_BOUNDS) as LimitName[]
  const changedLimits = Object.fromEntries(names.flatMap((n) => (limits[n] && Number(limits[n]) !== e.limits[n] ? [[n, Number(limits[n])]] : [])))
  const changes: ConfigChanges = {
    ...(model.trim() && model.trim() !== e.model_name ? { model_name: model.trim() } : {}),
    ...(instructions !== e.instructions ? { instructions } : {}),
    ...(removed.length ? { remove_tools: removed } : {}),
    ...(Object.keys(changedLimits).length ? { limits: changedLimits } : {}),
  }
  return (
    <form className="space-y-3" onSubmit={(ev) => { ev.preventDefault(); onSend(changes, reason.trim()) }}>
      <label className="block text-xs text-[var(--ls-muted)]">Model ({humanize(e.model_provider)})<input className={field} value={model} maxLength={120} onChange={(ev) => setModel(ev.target.value)} /></label>
      <label className="block text-xs text-[var(--ls-muted)]">Instructions<textarea className={field} rows={4} value={instructions} maxLength={24576} onChange={(ev) => setInstructions(ev.target.value)} /></label>
      <div className="grid gap-2 sm:grid-cols-3">
        {names.map((n) => (
          <label key={n} className="block text-xs text-[var(--ls-muted)]">{humanize(n)}
            <input type="number" className={field} min={LIMIT_BOUNDS[n][0]} max={LIMIT_BOUNDS[n][1]} value={limits[n] ?? e.limits[n] ?? ''} placeholder="Default" onChange={(ev) => setLimits({ ...limits, [n]: ev.target.value })} />
          </label>
        ))}
      </div>
      {e.tools.length ? (
        <fieldset className="text-xs"><legend className="mb-1 text-[var(--ls-muted)]">Tools to remove</legend>
          <div className="flex flex-wrap gap-x-4 gap-y-1">{e.tools.map((t) => (
            <label key={t} className="flex items-center gap-1.5 text-[var(--ls-ink)]"><input type="checkbox" checked={removed.includes(t)} onChange={(ev) => setRemoved(ev.target.checked ? [...removed, t] : removed.filter((x) => x !== t))} />{humanize(t)}</label>
          ))}</div>
        </fieldset>
      ) : null}
      <label className="block text-xs text-[var(--ls-muted)]">Reason (at least 10 characters, no personal details)<input className={field} required minLength={10} maxLength={500} value={reason} onChange={(ev) => setReason(ev.target.value)} /></label>
      <Button type="submit" size="sm" loading={busy} disabled={!Object.keys(changes).length || reason.trim().length < 10}>Send for approval</Button>
    </form>
  )
}

export const ConfigProposalsPanel: React.FC = () => {
  const [list, setList] = useState<ProposalList | null>(null)
  const [department, setDepartment] = useState('')
  const [pending, setPending] = useState<{ proposal: ConfigProposal; decision: Decision } | null>(null)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<{ tone: 'success' | 'danger'; text: string } | null>(null)
  const load = useCallback((signal?: AbortSignal) =>
    fetchProposals(signal).then(setList).catch((e: unknown) => {
      if (!signal?.aborted) setNotice({ tone: 'danger', text: e instanceof Error ? e.message : 'Proposals could not be loaded.' })
    }), [])
  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load])

  const attempt = async (work: () => Promise<string>) => {
    setBusy(true)
    setNotice(null)
    try {
      setNotice({ tone: 'success', text: await work() })
    } catch (e) {
      setNotice({ tone: 'danger', text: e instanceof Error ? e.message : 'The request failed.' })
    }
    setPending(null)
    setBusy(false)
    await load()
  }
  const employee = list?.employees.find((e) => e.department_id === department)
  if (list && !list.may_propose) return null
  return (
    <Panel title="AI employee change proposals" className="lg:col-span-2" note="A department administrator proposes. A platform administrator decides, and can roll back.">
      {notice ? <div className="mb-3"><InlineNotice tone={notice.tone} description={notice.text} onDismiss={() => setNotice(null)} /></div> : null}
      <div className="grid gap-6 lg:grid-cols-2">
        <div>
          {list?.items.length ? (
            <ul className="max-h-[480px] divide-y divide-[var(--ls-divider)] overflow-y-auto">{list.items.map((p) => (
              <li key={p.proposal_id} className="space-y-1.5 py-3 text-xs first:pt-0">
                <div className="flex items-start justify-between gap-3">
                  <span className="font-semibold text-[var(--ls-ink)]">{p.department_name ?? 'Department'}, <Age at={p.proposed_at} /></span>
                  <StatusBadge size="sm" tone={TONE[p.status]} label={humanize(p.status)} />
                </div>
                <p className="text-[var(--ls-ink-secondary)]">{p.reason}</p>
                <ul className="space-y-1">{p.differences.map((d) => (
                  <li key={d.field} className="break-words"><span className="font-medium text-[var(--ls-ink)]">{humanize(d.field)}:</span> <del className="text-[var(--ls-muted)]">{d.before.slice(0, 160)}</del> <ins className="no-underline">{d.after.slice(0, 160)}</ins></li>
                ))}</ul>
                {p.decision_note ? <p className="text-[var(--ls-muted)]">Decision: {p.decision_note}</p> : null}
                {list.may_decide ? (
                  <div className="flex flex-wrap gap-2">
                    {p.status === 'PENDING' ? (['approve', 'reject'] as const).map((d) => <SmallButton key={d} onClick={() => setPending({ proposal: p, decision: d })}>{DECISIONS[d][0]}</SmallButton>) : null}
                    {p.status === 'APPROVED' && p.previous_revision !== null ? <SmallButton onClick={() => setPending({ proposal: p, decision: 'rollback' })}>Roll back</SmallButton> : null}
                  </div>
                ) : null}
              </li>
            ))}</ul>
          ) : <Empty>{list ? 'No change is proposed.' : 'Proposals have not loaded.'}</Empty>}
        </div>
        <div>
          <h3 className="mb-2 text-xs font-semibold text-[var(--ls-ink)]">Propose a change</h3>
          <div className="mb-3"><Select aria-label="AI employee" value={department} onChange={(e) => setDepartment(e.target.value)}>
            <option value="">Choose an AI employee</option>
            {(list?.employees ?? []).map((e) => <option key={e.department_id} value={e.department_id}>{e.department_name}: {e.employee_name}</option>)}
          </Select></div>
          {employee ? (
            <ProposalForm key={`${department}${employee.draft_version}`} employee={employee} busy={busy} onSend={(changes, reason) => void attempt(async () => {
              await createProposal({ department_id: department, changes, reason })
              setDepartment('')
              return 'The proposal is waiting for a platform administrator.'
            })} />
          ) : null}
        </div>
      </div>
      <ConfirmDialog
        key={pending ? `${pending.proposal.proposal_id}${pending.decision}` : 'none'}
        open={Boolean(pending)} onClose={() => setPending(null)} loading={busy} requireRationale
        title={pending ? `${DECISIONS[pending.decision][0]}: ${pending.proposal.department_name ?? 'AI employee'}` : ''}
        description={pending ? DECISIONS[pending.decision][1] : ''}
        confirmLabel={pending ? DECISIONS[pending.decision][0] : undefined}
        consequenceText="Your account, the reason and the result are written to the audit log."
        rationalePlaceholder="Do not include names or phone numbers"
        onConfirm={async (reason) => {
          if (!pending) return
          await attempt(async () => {
            const done = await decideProposal(pending.proposal.proposal_id, pending.decision, reason.slice(0, 240))
            return `${humanize(done.status)}.${done.published_revision ? ` Version ${done.published_revision} is live.` : ''}`
          })
        }}
      />
    </Panel>
  )
}
