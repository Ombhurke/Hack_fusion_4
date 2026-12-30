'use client'
import React, { useEffect, useState } from 'react'
import { Button } from '../../components/ui'
import { decideAiProposal, fetchPendingAiProposals, type AiProposal } from '../department-ai/api'
import { humanize } from './operations/format'

interface Props { grievanceId: string; refreshToken: number; onDecided: () => void }

const TITLES: Record<string, string> = {
  PROPOSE_ASSIGNMENT: 'Assign an officer',
  PROPOSE_COMMUNICATION: 'Send a message to the contractor',
}
const words = (v: unknown) => (typeof v === 'string' ? v : '')

/** What the AI employee proposes for this case. Nothing happens until a person approves it here. */
export const AiProposalsCard: React.FC<Props> = ({ grievanceId, refreshToken, onDecided }) => {
  const [items, setItems] = useState<AiProposal[]>([])
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [message, setMessage] = useState<{ error: boolean; text: string } | null>(null)

  useEffect(() => {
    let active = true
    fetchPendingAiProposals(grievanceId)
      .then((list) => { if (active) setItems(Array.isArray(list) ? list : []) })
      .catch((e) => { if (active) setMessage({ error: true, text: e instanceof Error ? e.message : 'AI proposals could not be loaded.' }) })
    return () => { active = false }
  }, [grievanceId, refreshToken])

  if (!items.length && !message) return null

  const decide = async (p: AiProposal, decision: 'approve' | 'reject') => {
    if (note.trim().length < 3) {
      setMessage({ error: true, text: 'Write a short note first (at least 3 characters).' })
      return
    }
    setBusy(p.id)
    setMessage(null)
    try {
      const res = await decideAiProposal(p, decision, note.trim())
      // Only the recorded result counts: an approved message can still be blocked by a channel rule.
      const done = decision === 'reject' || res.execution_performed
      setMessage({
        error: !done,
        text: decision === 'reject' ? 'Proposal rejected.' : done ? 'Approved and carried out.' : `Approved, but not carried out. Status: ${humanize(res.approval.status)}.`,
      })
      setItems((list) => list.filter((x) => x.id !== p.id))
      setNote('')
      onDecided()
    } catch (e) {
      setMessage({ error: true, text: e instanceof Error ? e.message : 'The decision was not saved.' })
    } finally {
      setBusy(null)
    }
  }

  return (
    <section aria-labelledby="ai-proposals" className="space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
      <h3 id="ai-proposals" className="text-base font-semibold text-[var(--ls-ink)]">AI proposals for you to decide</h3>
      {items.map((p) => (
        <article key={p.id} className="space-y-1.5 border-t border-[var(--ls-divider)] pt-3 text-sm text-[var(--ls-ink)]">
          <h4 className="font-semibold">{TITLES[p.action_type] ?? humanize(p.action_type)}</h4>
          {p.rationale ? <p>{p.rationale}</p> : null}
          {words(p.action_payload.subject) ? <p className="font-medium">{words(p.action_payload.subject)}</p> : null}
          {words(p.action_payload.body_text) ? <p className="whitespace-pre-wrap text-[var(--ls-muted)]">{words(p.action_payload.body_text)}</p> : null}
          <div className="flex gap-2 pt-1">
            <Button size="sm" loading={busy === p.id} disabled={busy !== null} onClick={() => void decide(p, 'approve')}>Approve</Button>
            <Button size="sm" variant="secondary" disabled={busy !== null} onClick={() => void decide(p, 'reject')}>Reject</Button>
          </div>
        </article>
      ))}
      {items.length ? (
        <label className="block text-sm font-medium text-[var(--ls-ink)]">
          Note for the record
          <input
            type="text" value={note} maxLength={500} disabled={busy !== null} onChange={(e) => setNote(e.target.value)}
            className="mt-1 block w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-sm font-normal text-[var(--ls-ink)]"
          />
        </label>
      ) : null}
      {message ? <p role={message.error ? 'alert' : 'status'} className={`text-sm font-medium ${message.error ? 'text-[var(--ls-state-danger-fg)]' : 'text-[var(--ls-state-success-fg)]'}`}>{message.text}</p> : null}
    </section>
  )
}
