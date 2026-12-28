/**
 * V4 Coordination & Resolution Workbench (staff-scoped).
 *
 * Displays real persisted directory contact matching, editable formal Gmail drafting,
 * explicit officer Approve & Send, real Gmail reply sync + header correlation,
 * independent deadline clocks, internal proof, citizen verification, and final decision.
 *
 * Craft notes: 4px neutral grid, single #24586D accent, tabular-nums timestamps, zero
 * gradients/glows/emojis, zero fake data or auto-sends.
 */

import { useEffect, useRef, useState } from 'react'
import {
  type CoordinationEvidenceItemDto,
  type V4CoordinationSnapshotDto,
  approveAndSendCoordinationDraft,
  createInboundAttachmentSignedLink,
  ensureCaseProofPackage,
  fetchCaseCoordination,
  refreshSignedProofLink,
  reviewCaseEvidenceItem,
  saveCaseCoordinationDraft,
  startCaseCitizenVerification,
  submitCaseInternalProof,
  submitFinalOfficerDecision,
  syncCaseCoordinationReplies,
  uploadProofEvidenceFile,
} from './v4ApiClient'

export interface V4CoordinationPanelProps {
  caseId: string
  role: 'officer' | 'supervisor' | 'admin'
  authToken: string
  apiBaseUrl?: string
  refreshToken: number
  onMutated: () => void
  section?: 'all' | 'conversation' | 'evidence' | 'final_review'
  onSnapshotLoaded?: (snapshot: V4CoordinationSnapshotDto) => void
}

function formatClock(iso?: string | null): string {
  if (!iso) return 'Not set'
  const dt = new Date(iso)
  if (Number.isNaN(dt.getTime())) return iso
  return dt.toLocaleString(undefined, {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function V4CoordinationPanel({
  caseId,
  role,
  authToken,
  apiBaseUrl,
  refreshToken,
  onMutated,
  section = 'all',
  onSnapshotLoaded,
}: V4CoordinationPanelProps) {
  const [snap, setSnap] = useState<V4CoordinationSnapshotDto | null>(null)
  const [loadedKey, setLoadedKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)

  const currentKey = `${role}|${caseId}|${refreshToken}`
  const loading = loadedKey !== currentKey

  const [selectedContactDbId, setSelectedContactDbId] = useState<string>('')
  const [selectedChannel, setSelectedChannel] = useState<'email' | 'whatsapp' | 'both' | null>(null)
  const [waMessageNote, setWaMessageNote] = useState('')
  const [waPreviewTouched, setWaPreviewTouched] = useState(false)
  const [editingOutboundId, setEditingOutboundId] = useState<string | null>(null)
  const [draftSubject, setDraftSubject] = useState('')
  const [draftBody, setDraftBody] = useState('')
  const [confirmNote, setConfirmNote] = useState('')

  const [proofNote, setProofNote] = useState('')
  const [proofRequiresPhoto, setProofRequiresPhoto] = useState<boolean>(false)
  const [proofPolicyTouched, setProofPolicyTouched] = useState<boolean>(false)
  const [noPhotoJust, setNoPhotoJust] = useState('')
  const proofFileInputRef = useRef<HTMLInputElement | null>(null)
  const [signedLinkView, setSignedLinkView] = useState<{
    sourceRefId: string
    url: string
    expiresAt: string
  } | null>(null)
  const [reviewDrafts, setReviewDrafts] = useState<
    Record<string, { relevance: 'relevant' | 'irrelevant'; rationale: string }>
  >({})

  const [finalRationale, setFinalRationale] = useState('')
  const [overrideDispute, setOverrideDispute] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    let active = true
    void fetchCaseCoordination({
      role,
      caseId,
      authToken,
      apiBaseUrl,
      signal: controller.signal,
    }).then((res) => {
      if (!active || controller.signal.aborted) return
      setLoadedKey(currentKey)
      if (!res.ok) {
        if (res.kind !== 'unavailable') setError(res.message)
        return
      }
      setError(null)
      setSnap(res.data)
      onSnapshotLoaded?.(res.data)
      if (res.data.evidencePolicy && !proofPolicyTouched) {
        setProofRequiresPhoto(Boolean(res.data.evidencePolicy.photoRequired))
      }
      if (res.data.whatsappPreviewText && !waPreviewTouched) {
        setWaMessageNote(res.data.whatsappPreviewText)
      }
      const chosen =
        res.data.contacts.find((c) => c.isSelected)?.dbId ??
        res.data.contacts[0]?.dbId ??
        ''
      setSelectedContactDbId((prev) =>
        prev && res.data.contacts.some((c) => c.dbId === prev) ? prev : chosen,
      )
      const latestDraft = res.data.drafts.find(
        (d) => d.sendStatus === 'DRAFT' || d.sendStatus === 'PENDING_APPROVAL' || d.sendStatus === 'FAILED',
      )
      if (latestDraft) {
        setEditingOutboundId(latestDraft.outboundEmailId)
        setDraftSubject(latestDraft.subject)
        setDraftBody(latestDraft.bodyText)
      } else {
        setEditingOutboundId(null)
        setDraftSubject('')
        setDraftBody('')
      }
    })
    return () => {
      active = false
      controller.abort()
    }
  }, [apiBaseUrl, authToken, caseId, currentKey, onSnapshotLoaded, proofPolicyTouched, role, waPreviewTouched])

  const reload = async () => {
    const res = await fetchCaseCoordination({ role, caseId, authToken, apiBaseUrl })
    if (res.ok) {
      setSnap(res.data)
      onSnapshotLoaded?.(res.data)
      const latestDraft = res.data.drafts.find(
        (d) => d.sendStatus === 'DRAFT' || d.sendStatus === 'PENDING_APPROVAL' || d.sendStatus === 'FAILED',
      )
      if (latestDraft) {
        setEditingOutboundId(latestDraft.outboundEmailId)
        setDraftSubject(latestDraft.subject)
        setDraftBody(latestDraft.bodyText)
      } else {
        setEditingOutboundId(null)
        setDraftSubject('')
        setDraftBody('')
      }
    }
  }

  const handleGenerateOrSaveDraft = async (useOfficerEdits: boolean) => {
    if (!selectedContactDbId) {
      setError('Select a directory contact first.')
      return
    }
    setBusy(true)
    setError(null)
    setStatusMsg(null)
    const res = await saveCaseCoordinationDraft({
      role,
      caseId,
      contactDbId: selectedContactDbId,
      subject: useOfficerEdits && draftSubject.trim() ? draftSubject.trim() : undefined,
      bodyText: useOfficerEdits && draftBody.trim() ? draftBody.trim() : undefined,
      outboundEmailId: useOfficerEdits ? editingOutboundId : null,
      authToken,
      apiBaseUrl,
    })
    setBusy(false)
    if (!res.ok) {
      setError(res.message)
      return
    }
    setEditingOutboundId(res.data.outboundEmailId)
    setDraftSubject(res.data.subject)
    setDraftBody(res.data.bodyText)
    setStatusMsg(
      useOfficerEdits
        ? 'Draft edits saved. Review carefully before clicking Approve & Send.'
        : `Draft prepared for ${res.data.recipientName ?? res.data.recipientEmail}. Not sent yet.`,
    )
    await reload()
    onMutated()
  }

  const handleApproveAndSend = async (channelOverride?: 'email' | 'whatsapp' | 'both') => {
    const channel = channelOverride ?? effectiveChannel
    if (channel === 'whatsapp') {
      if (!selectedContactDbId) return
    } else if (!editingOutboundId) {
      return
    }
    setBusy(true)
    setError(null)
    setStatusMsg(null)
    const res = await approveAndSendCoordinationDraft({
      role,
      caseId,
      outboundEmailId: channel === 'whatsapp' ? null : editingOutboundId,
      contactDbId: selectedContactDbId || null,
      selectedChannel: channel,
      subject: channel === 'whatsapp' ? undefined : draftSubject.trim() || undefined,
      bodyText:
        channel === 'whatsapp'
          ? waMessageNote.trim() || undefined
          : draftBody.trim() || undefined,
      whatsappBodyText:
        channel === 'whatsapp' || channel === 'both'
          ? waMessageNote.trim() || undefined
          : undefined,
      officerConfirmationNote: confirmNote.trim(),
      authToken,
      apiBaseUrl,
    })
    setBusy(false)
    if (!res.ok) {
      setError(res.message)
      return
    }
    setConfirmNote('')
    setWaPreviewTouched(false)
    if (channel === 'whatsapp') {
      setStatusMsg(
        `WhatsApp work order queued (${res.data.whatsappStatus ?? res.data.sendStatus}).${
          res.data.gmailNotice ? ` ${res.data.gmailNotice}` : ''
        }`,
      )
    } else {
      setStatusMsg(
        res.data.sendStatus === 'SENT' || res.data.sendStatus === 'RECONCILED_ALREADY_SENT'
          ? `Email sent via Gmail (provider message ${res.data.providerMessageId ?? 'recorded'}).${
              res.data.whatsappStatus ? ` WhatsApp: ${res.data.whatsappStatus}.` : ''
            }`
          : `Send status: ${res.data.sendStatus}${res.data.errorDetail ? ` — ${res.data.errorDetail}` : ''}`,
      )
    }
    await reload()
    onMutated()
  }

  const handleSyncReplies = async () => {
    setBusy(true)
    setError(null)
    setStatusMsg(null)
    const res = await syncCaseCoordinationReplies({ role, caseId, authToken, apiBaseUrl })
    setBusy(false)
    if (!res.ok) {
      setError(res.message)
      return
    }
    setStatusMsg(res.data.note)
    await reload()
    onMutated()
  }

  const handleSubmitInternalProof = async () => {
    if (proofNote.trim().length < 5) {
      setError('Enter at least 5 characters describing inspection findings or proof.')
      return
    }
    setBusy(true)
    setError(null)
    setStatusMsg(null)
    const res = await submitCaseInternalProof({
      role,
      caseId,
      note: proofNote.trim(),
      requiresPhoto: proofRequiresPhoto,
      noPhotoJustification: proofRequiresPhoto ? null : noPhotoJust.trim() || proofNote.trim(),
      authToken,
      apiBaseUrl,
    })
    setBusy(false)
    if (!res.ok) {
      setError(res.message)
      return
    }
    setProofNote('')
    setNoPhotoJust('')
    setStatusMsg(`Proof package ${res.data.packageId} v${res.data.version} recorded (note alone does not verify closure).`)
    await reload()
    onMutated()
  }

  const handleUploadProofFile = async (file: File) => {
    if (!snap) return
    setBusy(true)
    setError(null)
    setStatusMsg(null)
    const pkgRes = await ensureCaseProofPackage({
      role,
      caseId,
      noPhotoNote: proofRequiresPhoto ? null : noPhotoJust.trim() || null,
      authToken,
      apiBaseUrl,
    })
    if (!pkgRes.ok) {
      setBusy(false)
      setError(pkgRes.message)
      return
    }
    const idempotencyKey = `proof:${caseId}:${pkgRes.data.packageId}:v${pkgRes.data.version}:${file.name}:${file.size}:${Date.now()}`
    const upRes = await uploadProofEvidenceFile({
      packageId: pkgRes.data.packageId,
      caseId,
      packageVersion: pkgRes.data.version,
      attemptNumber: pkgRes.data.attemptNumber,
      cycleId: pkgRes.data.cycleId ?? snap.consultationSummary?.cycleId ?? null,
      file,
      idempotencyKey,
      authToken,
      apiBaseUrl,
    })
    setBusy(false)
    if (proofFileInputRef.current) proofFileInputRef.current.value = ''
    if (!upRes.ok) {
      setError(upRes.message)
      return
    }
    setStatusMsg(
      upRes.data.uploadState === 'QUARANTINED'
        ? `File ${upRes.data.filename} was quarantined (${upRes.data.quarantineReason ?? 'failed validation'}).`
        : `File ${upRes.data.filename} stored (${upRes.data.uploadState}) — pending human verification before closure.`,
    )
    await reload()
    onMutated()
  }

  const handleOpenPreviewLink = async (item: CoordinationEvidenceItemDto) => {
    setBusy(true)
    setError(null)
    const res =
      item.sourceKind === 'inbound_email_attachment'
        ? await createInboundAttachmentSignedLink({
            role,
            caseId,
            attachmentId: item.sourceRefId,
            authToken,
            apiBaseUrl,
          })
        : await refreshSignedProofLink({
            evidenceId: item.sourceRefId,
            authToken,
            apiBaseUrl,
          })
    setBusy(false)
    if (!res.ok) {
      setError(res.message)
      return
    }
    setSignedLinkView({
      sourceRefId: item.sourceRefId,
      url: res.data.signed_url,
      expiresAt: res.data.expires_at,
    })
  }

  const handleReviewEvidence = async (
    item: CoordinationEvidenceItemDto,
    decision: 'verified' | 'rejected',
  ) => {
    if (!snap) return
    const key = `${item.sourceKind}:${item.sourceRefId}`
    const draft = reviewDrafts[key] ?? {
      relevance: decision === 'verified' ? 'relevant' : 'irrelevant',
      rationale: '',
    }
    const rationale = draft.rationale.trim()
    if (rationale.length < 5) {
      setError('Enter a review rationale (minimum 5 characters) before confirming or rejecting evidence.')
      return
    }
    const relevance: 'relevant' | 'irrelevant' =
      decision === 'verified' ? 'relevant' : draft.relevance
    setBusy(true)
    setError(null)
    setStatusMsg(null)
    const res = await reviewCaseEvidenceItem({
      role,
      caseId,
      sourceKind: item.sourceKind,
      sourceRefId: item.sourceRefId,
      decision,
      relevanceStatus: relevance,
      rationale,
      expectedEpoch: snap.epoch,
      expectedPackageVersion: item.packageVersion ?? null,
      expectedReviewRevision: item.reviewRevision,
      expectedContentSha256: item.contentSha256 || null,
      authToken,
      apiBaseUrl,
    })
    setBusy(false)
    if (!res.ok) {
      setError(res.message)
      return
    }
    setReviewDrafts((prev) => {
      const next = { ...prev }
      delete next[key]
      return next
    })
    setStatusMsg(
      `Evidence ${item.filename} marked ${res.data.decision} (rev ${res.data.reviewRevision}, adequacy: ${res.data.adequacyStatus}).`,
    )
    await reload()
    onMutated()
  }

  const handleStartVerification = async () => {
    setBusy(true)
    setError(null)
    setStatusMsg(null)
    const res = await startCaseCitizenVerification({
      role,
      caseId,
      citizenWindowHours: 72,
      authToken,
      apiBaseUrl,
    })
    setBusy(false)
    if (!res.ok) {
      setError(res.message)
      return
    }
    if (res.data.recoveredExisting) {
      setStatusMsg(
        `Recovered active verification cycle ${res.data.cycleId} (original deadline preserved: ${formatClock(res.data.citizenDueIso)}).${res.data.waitActive ? ' Durable wait active.' : ''}`,
      )
    } else {
      setStatusMsg(
        `Citizen verification cycle ${res.data.cycleId} opened (due ${formatClock(res.data.citizenDueIso)}). Silence does not close this case.`,
      )
    }
    await reload()
    onMutated()
  }

  const handleFinalDecision = async (decision: 'RESOLVE' | 'REQUEST_REWORK' | 'ESCALATE') => {
    if (finalRationale.trim().length < 5) {
      setError('Enter a rationale (minimum 5 characters) before recording the final decision.')
      return
    }
    setBusy(true)
    setError(null)
    setStatusMsg(null)
    const res = await submitFinalOfficerDecision({
      role,
      caseId,
      decision,
      rationale: finalRationale.trim(),
      nonPhotoJustification: noPhotoJust.trim() || null,
      overrideDispute,
      authToken,
      apiBaseUrl,
    })
    setBusy(false)
    if (!res.ok) {
      setError(res.message)
      return
    }
    setFinalRationale('')
    setStatusMsg(`${res.data.note} Official status: ${res.data.officialStatus}.`)
    await reload()
    onMutated()
  }

  if (loading && !snap) {
    return (
      <div className="rounded border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">
        Loading coordination directory and communication history…
      </div>
    )
  }
  if (!snap) return null

  const activeDraft = snap.drafts.find(
    (d) => d.outboundEmailId === editingOutboundId && ['DRAFT', 'PENDING_APPROVAL', 'FAILED'].includes(d.sendStatus),
  )
  const quarantinedComms = snap.communications.filter((c) => c.direction === 'quarantined')
  const selectedContact =
    snap.contacts.find((c) => c.dbId === selectedContactDbId) ?? null
  const selectedHasEmail = Boolean(selectedContact?.emailValid ?? selectedContact?.email)
  const selectedAllowsWhatsApp = Boolean(
    selectedContact?.preferredChannel === 'whatsapp' ||
      selectedContact?.preferredChannel === 'both' ||
      selectedContact?.allowedChannels?.includes('whatsapp'),
  )
  const emailChannelReady = Boolean(selectedHasEmail && snap.mailbox.canSendLive)
  const waChannelReady = Boolean(selectedAllowsWhatsApp && selectedContact?.whatsappReady)
  const bothChannelsReady = Boolean(emailChannelReady && waChannelReady)
  const effectiveChannel: 'email' | 'whatsapp' | 'both' =
    selectedChannel ??
    (bothChannelsReady
      ? 'both'
      : waChannelReady && !emailChannelReady
        ? 'whatsapp'
        : 'email')
  const threadComms = [...snap.communications]
    .filter(
      (c) =>
        c.direction === 'inbound' ||
        (c.direction === 'outbound' &&
          (c.channel === 'whatsapp' || c.deliveryStatus === 'SENT')),
    )
    .sort((a, b) => {
      const ta = new Date(a.receivedAtIso ?? a.sentAtIso ?? a.createdAtIso).getTime()
      const tb = new Date(b.receivedAtIso ?? b.sentAtIso ?? b.createdAtIso).getTime()
      return ta - tb
    })
  const showConversation = section === 'all' || section === 'conversation'
  const showEvidence = section === 'all' || section === 'evidence'
  const showFinalReview = section === 'all' || section === 'final_review'
  const gate = snap.resolutionGate ?? null
  const resolveBlocked = Boolean(
    snap.officialStatus === 'RESOLVED' ||
      snap.officialStatus === 'CLOSED' ||
      (gate && !gate.canResolve && !(overrideDispute && role !== 'officer' && ['partial', 'unresolved'].includes(gate.effectiveCitizenOutcome ?? ''))),
  )

  return (
    <div
      role="region"
      aria-label="External coordination and verification"
      className={`space-y-4 text-xs text-slate-900 ${section === 'all' ? 'border-t border-slate-200 pt-4' : ''}`}
    >
      {/* Next action & mailbox health strip */}
      {showConversation ? (
      <div className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3">
        <div className="space-y-1">
          <div className="text-xs font-medium text-slate-900">External coordination (Email &amp; WhatsApp)</div>
          <p className="text-xs text-slate-600">{snap.nextRequiredAction}</p>
          <p className="font-mono text-[11px] text-slate-500">
            Mailbox:{' '}
            {snap.mailbox.connected
              ? `${snap.mailbox.emailAddress} (${snap.mailbox.status})`
              : `${snap.mailbox.status}`}
            {' · '}
            Mode: {snap.mailbox.deliveryMode}
          </p>
          {snap.mailbox.lastSyncError ? (
            <p className="text-[11px] text-amber-900">Last sync issue: {snap.mailbox.lastSyncError}</p>
          ) : null}
        </div>
        <button
          type="button"
          disabled={busy || !snap.mailbox.connected}
          onClick={() => void handleSyncReplies()}
          className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-[#24586D] disabled:opacity-50"
        >
          Sync replies
        </button>
      </div>
      ) : null}

      {error ? (
        <p role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900">
          {error}
        </p>
      ) : null}
      {statusMsg ? (
        <p role="status" className="rounded border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-800">
          {statusMsg}
        </p>
      ) : null}

      {/* Separate deadline clocks (never conflated) */}
      {showEvidence ? (
      <dl className="grid grid-cols-1 gap-2 rounded-lg border border-slate-200 bg-white p-3 sm:grid-cols-4">
        <div>
          <dt className="text-[11px] text-slate-500">Official SLA due</dt>
          <dd className="mt-0.5 font-mono text-[11px] tabular-nums text-slate-900">
            {formatClock(snap.timers.officialSlaDueIso)}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] text-slate-500">Ack due</dt>
          <dd
            className={`mt-0.5 font-mono text-[11px] tabular-nums ${
              snap.timers.ackOverdue ? 'text-red-800' : 'text-slate-900'
            }`}
          >
            {formatClock(snap.timers.acknowledgementDueIso)}
            {snap.timers.ackOverdue ? ' (overdue)' : ''}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] text-slate-500">Committed ETA</dt>
          <dd
            className={`mt-0.5 font-mono text-[11px] tabular-nums ${
              snap.timers.commitmentOverdue ? 'text-amber-900' : 'text-slate-900'
            }`}
          >
            {formatClock(snap.timers.committedCompletionIso)}
            {snap.timers.commitmentOverdue ? ' (overdue)' : ''}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] text-slate-500">Citizen window due</dt>
          <dd className="mt-0.5 font-mono text-[11px] tabular-nums text-slate-900">
            {formatClock(snap.timers.citizenVerificationDueIso)}
          </dd>
        </div>
      </dl>
      ) : null}

      {/* Directory contact selection */}
      {showConversation ? (
      <div className="space-y-2 rounded-lg border border-slate-200 bg-white p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-xs font-medium text-slate-900">
              Matched directory contacts ({snap.departmentCode})
            </h3>
            <p className="text-[11px] text-slate-500">{snap.contactMatchNote}</p>
          </div>
          <span className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] text-slate-600">
            {snap.contractStatusLabel}
          </span>
        </div>

        {snap.contacts.length === 0 ? (
          <p className="text-xs text-amber-900">
            No active directory contacts available for this department.
          </p>
        ) : (
          <ul className="divide-y divide-slate-100 rounded border border-slate-200">
            {snap.contacts.map((c) => {
              const checked = selectedContactDbId === c.dbId
              const hasEmail = Boolean(c.emailValid ?? c.email)
              const pref = c.preferredChannel ?? 'email'
              const prefLabel =
                pref === 'both' ? 'Email + WhatsApp' : pref === 'whatsapp' ? 'WhatsApp' : 'Email'
              const showWa = Boolean(
                pref === 'whatsapp' || pref === 'both' || c.whatsappPhoneMasked || c.allowedChannels?.includes('whatsapp'),
              )
              return (
                <li
                  key={c.dbId}
                  className={`flex items-start gap-2.5 p-2.5 ${checked ? 'bg-slate-50' : 'bg-white'}`}
                >
                  <input
                    type="radio"
                    name={`contact-${caseId}`}
                    aria-label={`Select ${c.fullName}`}
                    checked={checked}
                    onChange={() => setSelectedContactDbId(c.dbId)}
                    className="mt-0.5 accent-[#24586D]"
                  />
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-xs font-medium text-slate-900">
                          {c.fullName} — {c.designation}
                        </span>
                        <span className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[10px] font-medium text-slate-700">
                          {prefLabel}
                        </span>
                      </div>
                      <span className="font-mono text-[11px] tabular-nums text-slate-500">
                        {c.contactId} · score {c.score}
                      </span>
                    </div>
                    <p className="text-[11px] text-slate-600">
                      {c.fieldTeam} · {hasEmail ? c.email : 'No valid email'} · {c.jurisdictionLabel ?? 'Department scope'}
                    </p>
                    {showWa ? (
                      <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
                        <span className="font-mono text-slate-600">
                          WhatsApp: {c.whatsappPhoneMasked ?? 'not set'}
                        </span>
                        <span className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-slate-700">
                          Consent: {c.whatsappOptInStatus ?? 'unknown'}
                        </span>
                        <span
                          className={`rounded border px-1.5 py-0.5 font-medium ${
                            c.whatsappWindowActive
                              ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                              : 'border-amber-200 bg-amber-50 text-amber-800'
                          }`}
                        >
                          {c.whatsappWindowActive ? '24h window open' : '24h window closed'}
                        </span>
                        <span
                          className={`rounded border px-1.5 py-0.5 font-medium ${
                            c.whatsappReady
                              ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                              : 'border-slate-200 bg-slate-100 text-slate-700'
                          }`}
                        >
                          {c.whatsappReady ? 'WA ready' : c.whatsappBlockedReason ?? 'WA unavailable'}
                        </span>
                      </div>
                    ) : null}
                    <p className="text-[11px] text-slate-500">
                      {c.matchReasons.join(' · ')}
                    </p>
                    {c.limitations ? (
                      <p className="text-[11px] text-slate-500">{c.limitations}</p>
                    ) : null}
                  </div>
                </li>
              )
            })}
          </ul>
        )}

        {/* Independent channel selector: Email / WhatsApp / Both */}
        {selectedContact ? (
          <div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-[11px] font-medium text-slate-700">Dispatch channel</span>
              <div
                role="radiogroup"
                aria-label="Dispatch channel"
                className="inline-flex rounded border border-slate-200 bg-white p-0.5"
              >
                {(
                  [
                    ['email', 'Email', selectedHasEmail],
                    ['whatsapp', 'WhatsApp', selectedAllowsWhatsApp],
                    ['both', 'Both', selectedHasEmail && selectedAllowsWhatsApp],
                  ] as Array<['email' | 'whatsapp' | 'both', string, boolean]>
                ).map(([ch, label, allowed]) => (
                  <button
                    key={ch}
                    type="button"
                    role="radio"
                    aria-checked={effectiveChannel === ch}
                    disabled={!allowed}
                    onClick={() => setSelectedChannel(ch)}
                    className={`rounded px-2.5 py-1 text-[11px] font-medium transition-colors ${
                      effectiveChannel === ch
                        ? 'bg-[#24586D] text-white'
                        : 'text-slate-700 hover:bg-slate-100'
                    } disabled:cursor-not-allowed disabled:opacity-40`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            {effectiveChannel === 'whatsapp' ? (
              <div className="space-y-2">
                {!snap.mailbox.canSendLive ? (
                  <p className="rounded border border-slate-200 bg-white px-2.5 py-1.5 text-[11px] text-slate-600">
                    Gmail mailbox unavailable ({snap.mailbox.status}). Dispatching via WhatsApp alone — no email receipt will be created.
                  </p>
                ) : null}
                <label className="block space-y-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[11px] font-medium text-slate-700">
                      WhatsApp message preview ({(snap.whatsappPreviewLang ?? 'en').toUpperCase()})
                    </span>
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-[10px] tabular-nums text-slate-500">
                        {waMessageNote.length} / 1600
                      </span>
                      {snap.whatsappPreviewText && waMessageNote !== snap.whatsappPreviewText ? (
                        <button
                          type="button"
                          onClick={() => {
                            setWaMessageNote(snap.whatsappPreviewText ?? '')
                            setWaPreviewTouched(false)
                          }}
                          className="text-[10px] font-medium text-[#24586D] underline hover:text-[#1E4B5D]"
                        >
                          Reset preview
                        </button>
                      ) : null}
                    </div>
                  </div>
                  <textarea
                    rows={12}
                    maxLength={1600}
                    aria-label="WhatsApp message preview"
                    value={waMessageNote}
                    onChange={(e) => {
                      setWaMessageNote(e.target.value)
                      setWaPreviewTouched(true)
                    }}
                    disabled={busy}
                    placeholder="Structured case-grounded WhatsApp work-order message."
                    className="w-full rounded border border-slate-300 bg-white px-3 py-2 font-sans text-xs leading-relaxed text-slate-900 focus:border-[#24586D] focus:outline-none focus:ring-1 focus:ring-[#24586D]"
                  />
                  <p className="text-[10px] text-slate-500">
                    Editable before approval. Exactly this text is persisted and sent upon clicking Approve &amp; send.
                  </p>
                </label>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={busy || !selectedContactDbId || !waChannelReady}
                    onClick={() => void handleApproveAndSend('whatsapp')}
                    className="rounded bg-[#24586D] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#1E4B5D] focus:outline-none focus:ring-2 focus:ring-[#24586D] disabled:opacity-50"
                  >
                    Approve &amp; send via WhatsApp
                  </button>
                  {!waChannelReady ? (
                    <span className="text-[11px] text-amber-900">
                      {selectedContact.whatsappBlockedReason ?? 'WhatsApp channel is not ready.'}
                    </span>
                  ) : null}
                </div>
              </div>
            ) : (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={busy || !selectedContactDbId || !selectedHasEmail || !snap.mailbox.connected}
                  onClick={() => void handleGenerateOrSaveDraft(false)}
                  className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-[#24586D] disabled:opacity-50"
                >
                  {effectiveChannel === 'both'
                    ? 'Generate dual-channel draft'
                    : 'Generate formal email draft'}
                </button>
                {effectiveChannel === 'both' && !waChannelReady ? (
                  <span className="text-[11px] text-amber-900">
                    WhatsApp blocked ({selectedContact.whatsappBlockedReason ?? 'not ready'}).
                  </span>
                ) : null}
                {!snap.mailbox.connected ? (
                  <span className="text-[11px] text-amber-900">
                    {snap.mailbox.disabledReason ?? 'Connect Gmail mailbox to prepare email drafts.'}
                  </span>
                ) : null}
              </div>
              {effectiveChannel === 'both' ? (
                <label className="block space-y-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[11px] font-medium text-slate-700">
                      WhatsApp message preview ({(snap.whatsappPreviewLang ?? 'en').toUpperCase()})
                    </span>
                    <span className="font-mono text-[10px] tabular-nums text-slate-500">
                      {waMessageNote.length} / 1600
                    </span>
                  </div>
                  <textarea
                    rows={10}
                    maxLength={1600}
                    aria-label="WhatsApp message preview"
                    value={waMessageNote}
                    onChange={(e) => {
                      setWaMessageNote(e.target.value)
                      setWaPreviewTouched(true)
                    }}
                    disabled={busy}
                    className="w-full rounded border border-slate-300 bg-white px-3 py-2 font-sans text-xs leading-relaxed text-slate-900 focus:border-[#24586D] focus:outline-none focus:ring-1 focus:ring-[#24586D]"
                  />
                  <p className="text-[10px] text-slate-500">
                    Editable independently of the email body. Exactly this text is persisted and sent via WhatsApp.
                  </p>
                </label>
              ) : null}
            </div>
            )}
          </div>
        ) : null}
      </div>
      ) : null}

      {/* Editable Formal Draft + Approve & Send (hidden when email is already SENT) */}
      {showConversation && activeDraft ? (
        <div className="space-y-3 rounded border border-slate-200 bg-white p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-xs font-medium text-slate-900">
                Editable coordination email draft
              </h3>
              <p className="text-[11px] text-slate-500">
                To: {activeDraft?.recipientName ?? 'Selected contact'}
                {activeDraft?.recipientDesignation ? ` (${activeDraft.recipientDesignation})` : ''}
                {activeDraft ? ` · ${activeDraft.recipientEmail}` : ''}
                {activeDraft?.draftSource ? ` · source: ${activeDraft.draftSource}` : ''}
              </p>
            </div>
            {activeDraft ? (
              <span className="rounded border border-slate-300 bg-slate-50 px-2 py-0.5 font-mono text-[11px] text-slate-800">
                {activeDraft.sendStatus}
              </span>
            ) : null}
          </div>

          <label className="block space-y-1">
            <span className="text-[11px] text-slate-600">Subject</span>
            <input
              type="text"
              value={draftSubject}
              onChange={(e) => setDraftSubject(e.target.value)}
              disabled={busy}
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 focus:border-[#24586D] focus:outline-none focus:ring-1 focus:ring-[#24586D]"
            />
          </label>

          <label className="block space-y-1">
            <span className="text-[11px] text-slate-600">Message body</span>
            <textarea
              rows={9}
              value={draftBody}
              onChange={(e) => setDraftBody(e.target.value)}
              disabled={busy}
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-[11px] leading-relaxed text-slate-900 focus:border-[#24586D] focus:outline-none focus:ring-1 focus:ring-[#24586D]"
            />
          </label>

          <div className="text-[11px] text-slate-500">
            Authorized citizen attachments:{' '}
            {snap.citizenAttachments.length > 0
              ? snap.citizenAttachments.map((a) => `${a.filename} (${a.sizeBytes} B)`).join(', ')
              : 'None uploaded'}
          </div>

          <label className="block space-y-1">
            <span className="text-[11px] text-slate-600">Approval note (optional)</span>
            <input
              type="text"
              value={confirmNote}
              onChange={(e) => setConfirmNote(e.target.value)}
              disabled={busy}
              placeholder="Confirm recipient and scope before sending"
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 focus:border-[#24586D] focus:outline-none focus:ring-1 focus:ring-[#24586D]"
            />
          </label>

          {activeDraft?.errorDetail ? (
            <p className="text-[11px] text-red-800">Last delivery error: {activeDraft.errorDetail}</p>
          ) : null}

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={busy || !selectedContactDbId}
              onClick={() => void handleGenerateOrSaveDraft(true)}
              className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-[#24586D] disabled:opacity-50"
            >
              Save draft edits
            </button>
            <button
              type="button"
              disabled={
                busy ||
                !editingOutboundId ||
                !emailChannelReady ||
                (effectiveChannel === 'both' && !waChannelReady)
              }
              onClick={() => void handleApproveAndSend(effectiveChannel)}
              className="rounded bg-[#24586D] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#1E4B5D] focus:outline-none focus:ring-2 focus:ring-[#24586D] disabled:opacity-50"
            >
              {effectiveChannel === 'both'
                ? 'Approve & send (Gmail + WhatsApp)'
                : 'Approve & send via Gmail'}
            </button>
            {!snap.mailbox.canSendLive && snap.mailbox.disabledReason ? (
              <span className="text-[11px] text-amber-900">{snap.mailbox.disabledReason}</span>
            ) : null}
          </div>
        </div>
      ) : null}

      {/* Chronological Email Thread: Sent Receipts + Correlated Replies + AI Assessments */}
      {showConversation && (snap.dispatches.length > 0 || threadComms.length > 0 || quarantinedComms.length > 0) ? (
        <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-medium text-slate-900">
              Unified chronological thread ({threadComms.length})
            </h3>
            {snap.dispatches.length > 0 ? (
              <span className="font-mono text-[10px] text-slate-500">
                {snap.dispatches.length} dispatch receipt{snap.dispatches.length === 1 ? '' : 's'}
              </span>
            ) : null}
          </div>

          {threadComms.length > 0 ? (
            <div className="space-y-1.5">
              <ul className="space-y-2.5">
                {threadComms.map((c) => {
                  const isOutbound = c.direction === 'outbound'
                  const stamp = c.receivedAtIso ?? c.sentAtIso ?? c.createdAtIso
                  return (
                    <li
                      key={c.commId}
                      className={`space-y-1.5 rounded-lg border p-3 text-[11px] ${
                        isOutbound
                          ? 'border-slate-200 bg-slate-50/80'
                          : 'border-[#24586D]/25 bg-white'
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${
                              c.channel === 'whatsapp'
                                ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                                : 'border-slate-200 bg-slate-100 text-slate-700'
                            }`}
                          >
                            {c.channel === 'whatsapp' ? 'WhatsApp' : 'Email'}
                          </span>
                          <span
                            className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${
                              isOutbound
                                ? 'border-slate-300 bg-white text-slate-700'
                                : 'border-[#24586D]/30 bg-[#F2F7F9] text-[#24586D]'
                            }`}
                          >
                            {isOutbound ? c.deliveryStatus : 'Reply'}
                          </span>
                          <span className="font-medium text-slate-900">{c.subject}</span>
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {!isOutbound && (c.displayBadge || c.interpretation) ? (
                            <span
                              className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${
                                c.displayTone === 'red'
                                  ? 'border-red-300 bg-red-50 text-red-900'
                                  : c.displayTone === 'amber'
                                    ? 'border-amber-300 bg-amber-50 text-amber-900'
                                    : c.displayTone === 'accent'
                                      ? 'border-[#24586D]/30 bg-[#F2F7F9] text-[#24586D]'
                                      : c.displayTone === 'slate'
                                        ? 'border-slate-300 bg-slate-100 text-slate-700'
                                        : c.claimsCompletion && !c.hasCompletionProof
                                          ? 'border-amber-300 bg-amber-50 text-amber-900'
                                          : 'border-slate-300 bg-slate-50 text-slate-800'
                              }`}
                            >
                              {c.displayBadge ?? c.interpretation}
                            </span>
                          ) : null}
                          {!isOutbound && c.effectMode === 'hold_no_advance' ? (
                            <span className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
                              no state change
                            </span>
                          ) : null}
                          {!isOutbound && c.assessmentSource ? (
                            <span className="rounded border border-slate-200 bg-white px-1.5 py-0.5 font-mono text-[10px] text-slate-500">
                              {c.assessmentSource === 'department_ai_model'
                                ? `AI${c.assessmentModel ? ` · ${c.assessmentModel}` : ''}`
                                : c.assessmentSource === 'guardrail_blocked_pending_review'
                                  ? 'guardrail held'
                                  : c.assessmentSource === 'deterministic_vagueness_guard'
                                    ? 'needs detail'
                                    : 'manual review pending'}
                            </span>
                          ) : null}
                          <span className="font-mono text-[10px] tabular-nums text-slate-500">
                            {formatClock(stamp)}
                          </span>
                        </div>
                      </div>
                      <p className="font-mono text-[10px] text-slate-500">
                        {c.channel === 'whatsapp'
                          ? `${isOutbound ? 'To' : 'From'} ${c.maskedCounterparty ?? 'unknown'}${c.providerLabel ? ` · ${c.providerLabel}` : ''} · ${c.deliveryStatus}`
                          : isOutbound
                            ? `To ${c.recipientEmail ?? 'recipient'} · ${c.deliveryStatus}`
                            : `From ${c.senderEmail ?? 'unknown'} · ${
                                c.senderAuthFailed ? 'sender auth failed' : 'sender authenticated'
                              }`}
                      </p>
                      {isOutbound ? (
                        <details className="pt-0.5">
                          <summary className="cursor-pointer text-[11px] font-medium text-slate-600 hover:text-slate-900">
                            View sent message
                          </summary>
                          <pre className="mt-1.5 whitespace-pre-wrap rounded border border-slate-200 bg-white p-2 font-sans text-[11px] leading-relaxed text-slate-700">
                            {c.bodyText}
                          </pre>
                        </details>
                      ) : (
                        <>
                          {c.interpretationSummary ? (
                            <p className="text-slate-800">{c.interpretationSummary}</p>
                          ) : null}
                          <details className="pt-0.5">
                            <summary className="cursor-pointer text-[10px] font-medium text-slate-500 hover:text-slate-800">
                              View raw reply text
                            </summary>
                            <pre className="mt-1.5 whitespace-pre-wrap rounded border border-slate-200 bg-slate-50 p-2 font-sans text-[11px] leading-relaxed text-slate-700">
                              {c.bodyText}
                            </pre>
                          </details>
                        </>
                      )}
                    {c.claimsCompletion && !c.hasCompletionProof ? (
                      <p className="rounded border border-amber-200 bg-amber-50 px-2 py-1 text-[10px] text-amber-950">
                        {c.photoRequired === false
                          ? 'Completion claimed without supporting inspection record or citizen confirmation. Do not resolve on claim alone.'
                          : 'Completion claimed without required validated evidence. Do not resolve without verification.'}
                      </p>
                    ) : null}
                    {c.recommendedNextAction ? (
                      <p className="text-[10px] text-slate-600">
                        Next step: {c.recommendedNextAction}
                      </p>
                    ) : null}
                    {c.etaHint ? (
                      <p className="font-mono text-[10px] text-slate-700">ETA hint: {c.etaHint}</p>
                    ) : null}
                    {c.rubricVersion || c.evidenceAdequacy ? (
                      <p className="font-mono text-[10px] text-slate-500">
                        {c.rubricVersion ? `Rubric: ${c.rubricVersion}` : ''}
                        {c.evidenceProfile ? ` · ${c.evidenceProfile}` : ''}
                        {c.photoRequired === false ? ' (photo optional)' : ''}
                        {c.evidenceAdequacy ? ` · evidence: ${c.evidenceAdequacy}` : ''}
                      </p>
                    ) : null}
                    {c.attachmentDetails && c.attachmentDetails.length > 0 ? (
                      <ul className="space-y-1 pt-0.5">
                        {c.attachmentDetails.map((ad, idx) => (
                          <li
                            key={`${c.commId}-att-${idx}`}
                            className={`rounded border px-2 py-1 text-[10px] ${
                              ad.validationStatus === 'VALIDATED'
                                ? 'border-slate-200 bg-slate-50 text-slate-800'
                                : 'border-red-200 bg-red-50 text-red-900'
                            }`}
                          >
                            <span className="font-medium">{ad.filename}</span>{' '}
                            <span className="font-mono">
                              · {ad.evidenceKind} · {ad.validationStatus}
                              {ad.sizeBytes ? ` · ${ad.sizeBytes} B` : ''}
                              {ad.sha256Prefix ? ` · sha256:${ad.sha256Prefix}` : ''}
                              {ad.exifStripped ? ' · EXIF stripped' : ''}
                            </span>
                            {ad.rejectionReason ? (
                              <span className="block text-[10px] text-red-800">
                                {ad.rejectionReason}
                              </span>
                            ) : null}
                          </li>
                        ))}
                      </ul>
                    ) : c.attachments.length > 0 ? (
                      <p className="text-[10px] text-slate-500">
                        Validated attachments: {c.attachments.join(', ')}
                      </p>
                    ) : null}
                  </li>
                  )
                })}
              </ul>
            </div>
          ) : null}

          {quarantinedComms.length > 0 ? (
            <div className="space-y-1.5">
              <div className="text-[11px] font-medium text-amber-900">
                Quarantined / uncorrelated messages ({quarantinedComms.length})
              </div>
              <ul className="divide-y divide-amber-100 rounded border border-amber-200 bg-amber-50/50">
                {quarantinedComms.map((c) => (
                  <li key={c.commId} className="space-y-0.5 p-2 text-[11px] text-amber-950">
                    <div className="font-medium">
                      {c.subject || '(no subject)'} —{' '}
                      {c.displayBadge ?? c.quarantineReason ?? c.interpretation}
                    </div>
                    <p className="text-[10px] text-amber-900">
                      {c.senderEmail}
                      {c.senderAuthFailed ? ' · sender auth failed' : ''}
                    </p>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Internal Proof, Citizen Verification & Final Officer Decision */}
      <div className={`grid grid-cols-1 gap-3 ${section === 'all' ? 'lg:grid-cols-2' : ''}`}>
        {showEvidence ? (
        <div className="space-y-2 rounded-lg border border-slate-200 bg-white p-3">
          <h3 className="text-xs font-medium text-slate-900">Internal proof &amp; citizen check</h3>
          {snap.evidencePolicy ? (
            <div className="space-y-1 rounded border border-slate-200 bg-slate-50 px-2.5 py-2 text-[11px] text-slate-700">
              <div className="flex flex-wrap items-center justify-between gap-1">
                <span className="font-medium text-slate-900">
                  {snap.evidencePolicy.photoRequired
                    ? 'Photo or authorized inspection proof required'
                    : 'Non-photo verification allowed'}
                  {snap.evidencePolicy.isSensitive ? ' · sensitive policy' : ''}
                </span>
                <span className="font-mono text-[10px] text-slate-500">
                  {snap.evidencePolicy.rubricVersion} · {snap.evidencePolicy.evidenceProfile}
                </span>
              </div>
              <p className="text-[11px] text-slate-600">{snap.evidencePolicy.missingProofGuidance}</p>
              <p className="text-[10px] text-slate-500">
                Validated file format alone does not confirm proof relevance; officer verification is required.
              </p>
            </div>
          ) : null}
          {snap.proofSummary ? (
            <p className="font-mono text-[11px] text-slate-600">
              Latest package: {snap.proofSummary.packageId} v{snap.proofSummary.version} ·{' '}
              {snap.proofSummary.requiresPhoto ? 'photo required' : 'non-photo allowed'} ·{' '}
              {snap.proofSummary.evidenceCount} stored file{snap.proofSummary.evidenceCount === 1 ? '' : 's'}
            </p>
          ) : (
            <p className="text-[11px] text-slate-500">
              No proof package yet. Upload a proof file to create one automatically.
            </p>
          )}

          {/* Real private proof upload */}
          <div className="flex flex-wrap items-center gap-2 rounded border border-dashed border-slate-300 bg-slate-50 p-2.5">
            <input
              ref={proofFileInputRef}
              type="file"
              accept="image/jpeg,image/png,image/webp,application/pdf"
              aria-label="Upload proof evidence file"
              disabled={busy}
              onChange={(e) => {
                const file = e.target.files?.[0]
                if (file) void handleUploadProofFile(file)
              }}
              className="sr-only"
            />
            <button
              type="button"
              disabled={busy}
              onClick={() => proofFileInputRef.current?.click()}
              className="rounded bg-[#24586D] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#1E4B5D] focus:outline-none focus:ring-2 focus:ring-[#24586D] disabled:opacity-50"
            >
              Upload proof file
            </button>
            <span className="text-[11px] text-slate-600">
              JPEG, PNG, WebP, or PDF (max 10 MB). Stored privately; requires officer review to qualify.
            </span>
          </div>

          {signedLinkView ? (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-200 bg-slate-50 px-2.5 py-2 text-[11px]">
              <span className="font-mono text-slate-600">
                Preview link ready · expires {formatClock(signedLinkView.expiresAt)}
              </span>
              <a
                href={signedLinkView.url}
                target="_blank"
                rel="noopener noreferrer"
                className="font-medium text-[#24586D] underline"
              >
                Open sanitized derivative
              </a>
            </div>
          ) : null}

          {/* Unified per-file evidence assessment & officer review list */}
          {(snap.evidenceItems ?? []).length > 0 ? (
            <ul className="space-y-2.5 pt-1" aria-label="Evidence verification queue">
              {(snap.evidenceItems ?? []).map((ei) => {
                const key = `${ei.sourceKind}:${ei.sourceRefId}`
                const draft = reviewDrafts[key] ?? {
                  relevance: (ei.relevanceStatus === 'irrelevant' ? 'irrelevant' : 'relevant') as
                    | 'relevant'
                    | 'irrelevant',
                  rationale: '',
                }
                return (
                  <li
                    key={key}
                    className="space-y-2 rounded-lg border border-slate-200 bg-slate-50/50 p-3 text-[11px]"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0 space-y-0.5">
                        <p className="truncate font-medium text-slate-900">{ei.filename}</p>
                        <p className="font-mono text-[10px] text-slate-500">
                          {ei.sourceRole} · {ei.sourceReceiptLabel} · sha256:{ei.contentSha256Prefix || 'none'} ·{' '}
                          {formatClock(ei.receivedAtIso)}
                        </p>
                      </div>
                      {ei.canSignLink ? (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleOpenPreviewLink(ei)}
                          className="rounded border border-slate-300 bg-white px-2 py-1 text-[11px] font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-50"
                        >
                          Preview link
                        </button>
                      ) : null}
                    </div>

                    <div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
                      <span className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-slate-700">
                        uploaded: {ei.uploadState}
                      </span>
                      <span className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-slate-700">
                        format: {ei.formatStatus}
                      </span>
                      <span className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-slate-700">
                        relevance: {ei.relevanceStatus}
                      </span>
                      <span className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-slate-700">
                        adequacy: {ei.adequacyStatus}
                      </span>
                      <span
                        className={`rounded border px-1.5 py-0.5 font-medium ${
                          ei.verificationStatus === 'verified' && ei.countsTowardClosure
                            ? 'border-emerald-300 bg-emerald-50 text-emerald-900'
                            : ei.verificationStatus === 'rejected'
                              ? 'border-red-300 bg-red-50 text-red-900'
                              : 'border-amber-300 bg-amber-50 text-amber-900'
                        }`}
                      >
                        review: {ei.verificationStatus}
                      </span>
                    </div>

                    {ei.quarantineReason ? (
                      <p className="text-[11px] text-red-800">{ei.quarantineReason}</p>
                    ) : null}
                    {ei.reviewRationale ? (
                      <p className="text-[11px] text-slate-600">
                        Latest review ({ei.reviewerRole ?? 'staff'}, rev {ei.reviewRevision}):{' '}
                        {ei.reviewRationale}
                      </p>
                    ) : null}

                    {ei.canReview ? (
                      <div className="flex flex-wrap items-center gap-2 border-t border-slate-200 pt-2">
                        <select
                          aria-label={`Relevance for ${ei.filename}`}
                          value={draft.relevance}
                          onChange={(e) =>
                            setReviewDrafts((prev) => ({
                              ...prev,
                              [key]: {
                                ...draft,
                                relevance: e.target.value as 'relevant' | 'irrelevant',
                              },
                            }))
                          }
                          className="rounded border border-slate-300 bg-white px-2 py-1 text-[11px] text-slate-900"
                        >
                          <option value="relevant">Relevant to case</option>
                          <option value="irrelevant">Irrelevant</option>
                        </select>
                        <input
                          type="text"
                          value={draft.rationale}
                          onChange={(e) =>
                            setReviewDrafts((prev) => ({
                              ...prev,
                              [key]: { ...draft, rationale: e.target.value },
                            }))
                          }
                          disabled={busy}
                          placeholder="Review rationale (min 5 chars)"
                          className="min-w-[180px] flex-1 rounded border border-slate-300 bg-white px-2 py-1 text-[11px] text-slate-900"
                        />
                        <button
                          type="button"
                          disabled={busy || draft.relevance !== 'relevant'}
                          onClick={() => void handleReviewEvidence(ei, 'verified')}
                          className="rounded bg-[#24586D] px-2.5 py-1 text-[11px] font-medium text-white hover:bg-[#1E4B5D] disabled:opacity-50"
                        >
                          Confirm verified
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleReviewEvidence(ei, 'rejected')}
                          className="rounded border border-red-200 bg-white px-2.5 py-1 text-[11px] font-medium text-red-800 hover:bg-red-50 disabled:opacity-50"
                        >
                          Reject
                        </button>
                      </div>
                    ) : ei.reviewDisabledReason ? (
                      <p className="text-[10px] text-slate-500">{ei.reviewDisabledReason}</p>
                    ) : null}
                  </li>
                )
              })}
            </ul>
          ) : null}

          <textarea
            rows={2}
            value={proofNote}
            onChange={(e) => setProofNote(e.target.value)}
            disabled={busy}
            placeholder="Optional inspection note (note alone does not verify closure)"
            className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 focus:border-[#24586D] focus:outline-none focus:ring-1 focus:ring-[#24586D]"
          />
          <label className="flex items-center gap-2 text-[11px] text-slate-700">
            <input
              type="checkbox"
              checked={proofRequiresPhoto}
              onChange={(e) => {
                setProofPolicyTouched(true)
                setProofRequiresPhoto(e.target.checked)
              }}
              disabled={Boolean(snap.evidencePolicy?.photoRequired || snap.evidencePolicy?.isSensitive)}
              className="accent-[#24586D]"
            />
            Require photo evidence before closure
            {snap.evidencePolicy && !snap.evidencePolicy.photoRequired ? ' (optional for this category)' : ''}
          </label>
          {!proofRequiresPhoto ? (
            <input
              type="text"
              value={noPhotoJust}
              onChange={(e) => setNoPhotoJust(e.target.value)}
              disabled={busy}
              placeholder="Document non-photo justification (min 10 chars)"
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
            />
          ) : null}
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleSubmitInternalProof()}
              className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-[#24586D] disabled:opacity-50"
            >
              Submit internal proof
            </button>
            <button
              type="button"
              disabled={
                busy ||
                snap.officialStatus === 'RESOLVED' ||
                snap.officialStatus === 'CLOSED' ||
                (snap.consultationSummary?.status === 'ACTIVE' &&
                  snap.consultationSummary.waitState !== 'missing_wait') ||
                snap.consultationSummary?.waitState === 'expired'
              }
              onClick={() => void handleStartVerification()}
              className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-[#24586D] disabled:opacity-50"
            >
              {snap.consultationSummary?.waitState === 'response_received'
                ? 'Response received'
                : snap.consultationSummary?.waitState === 'expired'
                  ? 'Verification expired'
                  : snap.consultationSummary?.status === 'ACTIVE'
                    ? snap.consultationSummary.waitState === 'missing_wait'
                      ? 'Attach durable wait'
                      : 'Verification active'
                    : 'Start citizen verification'}
            </button>
          </div>
          {snap.consultationSummary ? (
            <p className="font-mono text-[11px] tabular-nums text-slate-600">
              Cycle {snap.consultationSummary.cycleId} ({snap.consultationSummary.status}) ·{' '}
              due {formatClock(snap.consultationSummary.citizenDueIso)} ·{' '}
              {snap.consultationSummary.waitState === 'response_received'
                ? 'response received (wait completed)'
                : snap.consultationSummary.waitState === 'expired'
                  ? 'expired — review required'
                  : snap.consultationSummary.waitState === 'missing_wait'
                    ? 'wait pending recovery'
                    : 'durable wait active'}{' '}
              · {snap.consultationSummary.replyCount} reply(s)
              {snap.consultationSummary.latestOutcome
                ? ` · latest effective: ${snap.consultationSummary.latestOutcome}`
                : ' · silence is not resolution'}
            </p>
          ) : null}
        </div>
        ) : null}

        {showFinalReview ? (
        <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-medium text-slate-900">Final officer decision &amp; safety gate</h3>
            {gate ? (
              <span
                className={`rounded border px-2 py-0.5 text-[11px] font-medium ${
                  gate.canResolve
                    ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                    : 'border-amber-200 bg-amber-50 text-amber-900'
                }`}
              >
                {gate.canResolve ? 'Ready to resolve' : 'Blocked by policy gate'}
              </span>
            ) : null}
          </div>
          {gate ? (
            <div className="space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3 text-[11px]">
              <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                <div>
                  <dt className="text-slate-500">Current epoch</dt>
                  <dd className="font-mono tabular-nums text-slate-900">e{gate.currentEpoch}</dd>
                </div>
                <div>
                  <dt className="text-slate-500">Verified proof</dt>
                  <dd className="font-mono tabular-nums text-slate-900">
                    {gate.finalizedEvidenceCount} file{gate.finalizedEvidenceCount === 1 ? '' : 's'}
                    {gate.adequateInboundEvidenceCount > 0
                      ? ` + ${gate.adequateInboundEvidenceCount} reply`
                      : ''}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500">Citizen reply</dt>
                  <dd className="font-mono text-slate-900">
                    {gate.effectiveCitizenOutcome ?? 'none'}
                    {gate.hasLateOrConflictingReply ? ' (review)' : ''}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500">Evidence policy</dt>
                  <dd className="text-slate-900">
                    {gate.requiresVerifiedEvidence ? 'Verified proof required' : 'Proof or confirm'}
                  </dd>
                </div>
              </dl>
              {gate.blockingReasons.length > 0 ? (
                <ul className="list-disc space-y-1 pl-4 text-amber-950">
                  {gate.blockingReasons.map((reason, idx) => (
                    <li key={idx}>{reason}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
          <p className="text-[11px] text-slate-500">
            Short non-photo notes, empty proof packages, merely format-validated attachments, citizen silence, or uncertain replies never suffice for closure.
          </p>
          <textarea
            rows={2}
            value={finalRationale}
            onChange={(e) => setFinalRationale(e.target.value)}
            disabled={busy}
            placeholder="Record verification rationale before resolving, requesting rework, or escalating"
            className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 focus:border-[#24586D] focus:outline-none focus:ring-1 focus:ring-[#24586D]"
          />
          {role !== 'officer' &&
          gate?.effectiveCitizenOutcome &&
          ['partial', 'unresolved'].includes(gate.effectiveCitizenOutcome) ? (
            <label className="flex items-center gap-2 text-[11px] text-amber-900">
              <input
                type="checkbox"
                checked={overrideDispute}
                onChange={(e) => setOverrideDispute(e.target.checked)}
                className="accent-[#24586D]"
              />
              Supervisor override of citizen dispute
            </label>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy || resolveBlocked}
              onClick={() => void handleFinalDecision('RESOLVE')}
              className="rounded bg-[#24586D] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#1E4B5D] focus:outline-none focus:ring-2 focus:ring-[#24586D] disabled:opacity-50"
            >
              Mark resolved
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleFinalDecision('REQUEST_REWORK')}
              className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-[#24586D] disabled:opacity-50"
            >
              Request rework
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleFinalDecision('ESCALATE')}
              className="rounded border border-amber-300 bg-white px-3 py-1.5 text-xs font-medium text-amber-900 hover:bg-amber-50 focus:outline-none focus:ring-2 focus:ring-amber-400 disabled:opacity-50"
            >
              Escalate
            </button>
          </div>
        </div>
        ) : null}
      </div>
    </div>
  )
}
