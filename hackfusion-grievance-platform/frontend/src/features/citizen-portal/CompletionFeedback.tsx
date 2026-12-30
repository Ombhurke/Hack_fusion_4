import { useEffect, useState } from 'react'
import { getCurrentAccessToken } from '../../services/authService'
import { CitizenConsultationCard, type CitizenOutcomeOption, type ConsultationLocale } from '../v4-consultation'
import { useV4CaseWorkspace } from '../v4-portals/useV4CaseWorkspace'
import { submitConsultationReply } from '../v4-portals/v4ApiClient'

export function CompletionFeedback({ caseId, accountId, locale }: {
  caseId: string
  accountId: string
  locale: ConsultationLocale
}) {
  const [token, setToken] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState<{ cycle: string; outcome: CitizenOutcomeOption; late: boolean } | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    void getCurrentAccessToken().then(value => {
      if (active) setToken(value)
    }).catch(() => {
      if (active) setError('Please sign in again to view verification requests.')
    })
    return () => { active = false }
  }, [accountId])
  const ws = useV4CaseWorkspace({ caseId, accountId, serverRole: 'citizen', authToken: token })
  const data = ws.data
  const cycle = data?.consultation
  if (error && !cycle) return <p role="alert">{error}</p>
  if (ws.status === 'failed' || ws.status === 'unavailable') {
    return <button type="button" onClick={ws.reload}>Retry loading verification requests</button>
  }
  if (!data || data.caseId !== caseId || data.role !== 'citizen' || !cycle || !token) return null

  async function reply(outcome: CitizenOutcomeOption) {
    if (busy || !cycle || !data?.capabilities?.canSubmitConsultation) return
    setBusy(true)
    setError('')
    try {
      const authToken = await getCurrentAccessToken()
      if (!authToken) throw new Error()
      const result = await submitConsultationReply({
        cycleId: cycle.cycleId, caseId, epoch: data.epoch, outcome, authToken,
      })
      if (!result.ok) {
        setError(result.message)
        return
      }
      setSaved({ cycle: cycle.cycleId, outcome, late: result.data.reply.is_late })
      ws.reload()
    } catch {
      setError('Could not confirm your response. Refresh the grievance to check its status.')
    } finally {
      setBusy(false)
    }
  }

  const current = saved?.cycle === cycle.cycleId ? saved : null
  return (
    <div className="space-y-2">
      <CitizenConsultationCard {...cycle} trackingRef={data.trackingRef} locale={locale}
        currentOutcome={current?.outcome} disabled={busy || !data.capabilities?.canSubmitConsultation}
        onSubmitOutcome={reply} />
      {error && <p role="alert">{error}</p>}
      <p role="status" className="text-sm text-[var(--ls-ink)]">
        {current?.late ? 'Your late response was recorded for review.' : data.nextPermittedAction}
      </p>
    </div>
  )
}
