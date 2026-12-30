'use client'
import React, { useEffect, useState } from 'react'
import { fetchContractorWorkspace, signContractorEvidenceUrl, type ContractorCompletionEvidenceItem } from '../../contractor-portal/contractorApi'
import { featureAuthFetch } from '../../sharedAuthFetch'
import { requestStaffComplaintAttachmentSignedUrl } from '../../status-transitions/api'
import type { CityCase } from './operationsApi'
import { humanize } from './format'
import { Age, Empty, SmallButton } from './parts'

interface Attachment { id: string; verified_mime_type: string }

const Photo: React.FC<{ alt: string; mime: string; sign: () => Promise<{ signed_url: string }> }> = ({ alt, mime, sign }) => {
  const [url, setUrl] = useState<string | null>(null)
  const [state, setState] = useState<'idle' | 'loading' | 'failed'>('idle')
  const open = async () => {
    setState('loading')
    try {
      const { signed_url } = await sign()
      setUrl(signed_url)
      setState('idle')
    } catch {
      setState('failed')
    }
  }
  if (url && mime.startsWith('image/')) {
    return <img src={url} alt={alt} onError={() => { setUrl(null); setState('failed') }} className="max-h-44 w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] object-contain" />
  }
  if (url) return <a href={url} target="_blank" rel="noreferrer" className="text-xs font-semibold text-[var(--ls-brand)] underline">Open file</a>
  return (
    <SmallButton onClick={() => void open()} disabled={state === 'loading'} className="w-full">
      {state === 'loading' ? 'Opening…' : state === 'failed' ? 'File unavailable. Try again' : `Show ${mime.startsWith('image/') ? 'photo' : 'file'}`}
    </SmallButton>
  )
}

/** Files open one at a time through the existing signed links, which check access on the server. */
export const EvidenceCompare: React.FC<{ record: CityCase }> = ({ record }) => {
  const { tracking_ref: ref, grievance_id: id } = record
  const [before, setBefore] = useState<Attachment[] | null>(null)
  const [after, setAfter] = useState<ContractorCompletionEvidenceItem[] | null>(null)
  const [failed, setFailed] = useState<string[]>([])

  useEffect(() => {
    let active = true
    void Promise.allSettled([
      featureAuthFetch(`/officer/grievances/${encodeURIComponent(ref)}/attachments`).then(async (r) => {
        if (!r.ok) throw new Error(String(r.status))
        return (await r.json()) as Attachment[]
      }),
      fetchContractorWorkspace({ grievanceRefOrId: ref }),
    ]).then(([attachments, workspace]) => {
      if (!active) return
      setBefore(attachments.status === 'fulfilled' ? attachments.value : null)
      setAfter(workspace.status === 'fulfilled'
        ? workspace.value.assignments.filter((a) => a.grievance_id === id).flatMap((a) => a.evidence)
        : null)
      setFailed([
        ...(attachments.status === 'rejected' ? ['reported files'] : []),
        ...(workspace.status === 'rejected' ? ['completion files'] : []),
      ])
    })
    return () => { active = false }
  }, [ref, id])

  return (
    <div className="space-y-2">
      {failed.length ? <p role="status" className="text-xs text-[var(--ls-state-warning-fg)]">Could not load {failed.join(' and ')}.</p> : null}
      <div className="grid grid-cols-2 gap-3">
        <div className="space-y-2">
          <h4 className="text-xs font-semibold text-[var(--ls-ink)]">Reported by the citizen</h4>
          {before?.length ? before.map((a, i) => (
            <Photo key={a.id} alt={`Reported condition ${i + 1}`} mime={a.verified_mime_type} sign={() => requestStaffComplaintAttachmentSignedUrl(ref, a.id)} />
          )) : <Empty>{record.evidence.citizen_attachments ? `${record.evidence.citizen_attachments} recorded` : 'No file recorded'}</Empty>}
        </div>
        <div className="space-y-2">
          <h4 className="text-xs font-semibold text-[var(--ls-ink)]">Submitted after work</h4>
          {after?.length ? after.map((e, i) => (
            <div key={e.id} className="space-y-1">
              <Photo alt={`Completed work ${i + 1}`} mime={e.verified_mime_type} sign={() => signContractorEvidenceUrl(e.id)} />
              <p className="text-[11px] text-[var(--ls-muted)]">{humanize(e.verification_status)}, <Age at={e.submitted_at} /></p>
            </div>
          )) : <Empty>{record.evidence.completion_items ? `${record.evidence.completion_items} recorded` : 'No file recorded'}</Empty>}
        </div>
      </div>
    </div>
  )
}
