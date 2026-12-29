import React, { useEffect, useState } from 'react'
import { getCurrentAccessToken } from '../../services/authService'

const API_BASE = `${((import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() ?? '').replace(/\/+$/, '')}/api/v1`

interface WhatsAppConfigStatus {
  enabled: boolean
  send_enabled: boolean
  live_ready: boolean
  provider?: 'twilio' | 'meta_cloud'
  graph_api_version?: string | null
  webhook_url?: string | null
  missing_settings: string[]
  templates_configured: Record<string, boolean>
  max_messages_per_day: number
  max_messages_per_case_per_day: number
  max_total_outbound_messages?: number | null
  allowlist_active?: boolean
  allowlist_count?: number
  spend_cap_usd: number
  estimated_unit_cost_usd?: number
}

interface WhatsAppInboundAttachmentView {
  attachment_id: string
  webhook_event_id: string
  communication_id: string | null
  provider_media_id: string | null
  filename: string
  declared_mime_type: string | null
  verified_mime_type: string | null
  size_bytes: number
  sha256_prefix: string | null
  exif_stripped: boolean
  original_status: 'VALIDATED' | 'REJECTED' | 'FAILED_FETCH' | 'FAILED_UPLOAD'
  effective_status: 'VALIDATED' | 'REJECTED' | 'FAILED_FETCH' | 'FAILED_UPLOAD'
  rejection_reason: string | null
  http_status: number | null
  meta_error_code: string | null
  meta_error_subcode: string | null
  credential_blocked: boolean
  fetch_stage: string | null
  retry_count: number
  max_retries: number
  can_retry: boolean
  preview_available: boolean
  proof_verified: boolean
  semantic_relevance: 'unassessed' | 'relevant' | 'irrelevant'
  message_blocked: boolean
  recovered_at: string | null
}

interface WhatsAppMessageView {
  id: string
  direction: 'outbound' | 'inbound'
  flow_kind: string
  delivery_status: string
  masked_counterparty: string | null
  body_preview: string
  media_count: number
  attachments?: WhatsAppInboundAttachmentView[]
  message_blocked?: boolean
  error_code: string | null
  provider_message_sid: string | null
  created_at: string | null
}

interface SignedPreviewState {
  attachmentId: string
  signedUrl: string
  expiresAt: string
  filename: string
  mimeType: string
}

interface Props {
  caseId?: string
}

export const WhatsAppChannelStatusPanel: React.FC<Props> = ({ caseId }) => {
  const [config, setConfig] = useState<WhatsAppConfigStatus | null>(null)
  const [metaCredentialBlocked, setMetaCredentialBlocked] = useState(false)
  const [messages, setMessages] = useState<WhatsAppMessageView[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [retryingId, setRetryingId] = useState<string | null>(null)
  const [previewingId, setPreviewingId] = useState<string | null>(null)
  const [preview, setPreview] = useState<SignedPreviewState | null>(null)
  const [reloadTick, setReloadTick] = useState(0)

  useEffect(() => {
    let active = true
    setLoading(true)
    setError(null)
    void (async () => {
      try {
        const token = await getCurrentAccessToken()
        if (!token) return
        if (caseId) {
          const res = await fetch(
            `${API_BASE}/whatsapp/cases/${encodeURIComponent(caseId)}/messages`,
            { headers: { Authorization: `Bearer ${token}` } },
          )
          if (!res.ok) {
            throw new Error(
              res.status === 403
                ? 'Authorized department role required for case WhatsApp logs.'
                : 'WhatsApp case status unavailable.',
            )
          }
          const data = (await res.json()) as {
            config_status: WhatsAppConfigStatus
            meta_credential_blocked?: boolean
            messages: WhatsAppMessageView[]
          }
          if (!active) return
          setConfig(data.config_status)
          setMetaCredentialBlocked(Boolean(data.meta_credential_blocked))
          setMessages(data.messages)
        } else {
          const res = await fetch(`${API_BASE}/whatsapp/status`, {
            headers: { Authorization: `Bearer ${token}` },
          })
          if (!res.ok) throw new Error('WhatsApp readiness status unavailable.')
          const data = (await res.json()) as WhatsAppConfigStatus
          if (!active) return
          setConfig(data)
          setMetaCredentialBlocked(false)
          setMessages([])
        }
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : 'Load failed.')
      } finally {
        if (active) setLoading(false)
      }
    })()
    return () => {
      active = false
    }
  }, [caseId, reloadTick])

  const handleRetryAttachment = async (att: WhatsAppInboundAttachmentView) => {
    if (!caseId) return
    setRetryingId(att.attachment_id)
    setError(null)
    setNotice(null)
    try {
      const token = await getCurrentAccessToken()
      if (!token) throw new Error('Sign in required to retry attachment recovery.')
      const res = await fetch(
        `${API_BASE}/whatsapp/cases/${encodeURIComponent(caseId)}/attachments/${encodeURIComponent(att.attachment_id)}/retry`,
        {
          method: 'POST',
          headers: { Authorization: `Bearer ${token}` },
        },
      )
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string }
        throw new Error(body.detail || `Retry failed (HTTP ${res.status}).`)
      }
      const data = (await res.json()) as {
        outcome: string
        message: string
      }
      setNotice(data.message)
      setReloadTick((t) => t + 1)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Attachment retry failed.')
    } finally {
      setRetryingId(null)
    }
  }

  const handlePreviewAttachment = async (att: WhatsAppInboundAttachmentView) => {
    if (!caseId) return
    setPreviewingId(att.attachment_id)
    setError(null)
    try {
      const token = await getCurrentAccessToken()
      if (!token) throw new Error('Sign in required to preview attachment.')
      const res = await fetch(
        `${API_BASE}/whatsapp/cases/${encodeURIComponent(caseId)}/attachments/${encodeURIComponent(att.attachment_id)}/signed-url`,
        {
          method: 'POST',
          headers: { Authorization: `Bearer ${token}` },
        },
      )
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string }
        throw new Error(body.detail || `Preview link failed (HTTP ${res.status}).`)
      }
      const data = (await res.json()) as {
        signed_url: string
        expires_at: string
        filename: string
        mime_type: string
      }
      setPreview({
        attachmentId: att.attachment_id,
        signedUrl: data.signed_url,
        expiresAt: data.expires_at,
        filename: data.filename,
        mimeType: data.mime_type,
      })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Preview unavailable.')
    } finally {
      setPreviewingId(null)
    }
  }

  const formatBytes = (bytes: number) => {
    if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
    if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`
    return `${bytes} B`
  }

  const providerLabel =
    config?.provider === 'meta_cloud' ? 'Meta WhatsApp Cloud API' : 'Twilio WhatsApp'

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-4 text-slate-900">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h4 className="text-xs font-semibold text-slate-900">WhatsApp Channel Status</h4>
          <p className="text-[11px] text-slate-500">
            {caseId
              ? `Stored outbound/inbound ${providerLabel} receipts linked to this grievance.`
              : `${providerLabel} readiness, template approval state, webhook path, and spend caps.`}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {config?.provider ? (
            <span className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-700">
              {config.provider === 'meta_cloud'
                ? `Meta Cloud${config.graph_api_version ? ` · ${config.graph_api_version}` : ''}`
                : 'Twilio'}
            </span>
          ) : null}
          <span
            className={`rounded border px-2 py-0.5 text-[11px] font-medium ${
              config?.live_ready
                ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                : 'border-amber-200 bg-amber-50 text-amber-800'
            }`}
          >
            {config?.live_ready ? 'Live ready' : 'Sending disabled'}
          </span>
        </div>
      </div>

      {config && !config.live_ready ? (
        <div className="mb-3 rounded border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700">
          <p className="font-medium text-slate-800">{providerLabel} is fail-closed.</p>
          {config.missing_settings.length > 0 ? (
            <p className="mt-1 text-slate-600">
              Missing: {config.missing_settings.join(', ')}
            </p>
          ) : (
            <p className="mt-1 text-slate-600">
              Enable WHATSAPP_ENABLED and WHATSAPP_SEND_ENABLED once templates and webhook verification are complete.
            </p>
          )}
        </div>
      ) : null}

      {config && !caseId && config.webhook_url ? (
        <div className="mb-3 rounded border border-slate-200 bg-slate-50 px-3 py-2 text-[11px]">
          <span className="font-medium text-slate-600">Webhook callback: </span>
          <code className="break-all font-mono text-slate-800">{config.webhook_url}</code>
        </div>
      ) : null}

      {config ? (
        <div className="mb-3 grid grid-cols-2 gap-2 sm:grid-cols-5">
          <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
            <div className="text-[11px] text-slate-500">Test / daily cap</div>
            <div className="text-xs font-semibold text-slate-900">
              {config.max_total_outbound_messages != null
                ? `${config.max_total_outbound_messages} total / ${config.max_messages_per_day}/day`
                : `${config.max_messages_per_day}/day`}
            </div>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
            <div className="text-[11px] text-slate-500">Per-case cap</div>
            <div className="text-xs font-semibold text-slate-900">
              {config.max_messages_per_case_per_day}/day
            </div>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
            <div className="text-[11px] text-slate-500">Recipient allowlist</div>
            <div className="text-xs font-semibold text-slate-900">
              {config.allowlist_active
                ? `${config.allowlist_count ?? 0} exact E.164`
                : 'Unrestricted'}
            </div>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
            <div className="text-[11px] text-slate-500">Spend cap</div>
            <div className="text-xs font-semibold text-slate-900">
              ${config.spend_cap_usd.toFixed(2)}
            </div>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
            <div className="text-[11px] text-slate-500">Est. unit cost</div>
            <div className="text-xs font-semibold text-slate-900">
              ${(config.estimated_unit_cost_usd ?? 0).toFixed(4)}
            </div>
          </div>
        </div>
      ) : null}

      {config && !caseId ? (
        <div className="grid gap-1.5 sm:grid-cols-3">
          {Object.entries(config.templates_configured).map(([key, ready]) => (
            <div
              key={key}
              className="flex items-center justify-between rounded border border-slate-200 px-2.5 py-1.5 text-[11px]"
            >
              <span className="truncate text-slate-700">{key.replace(/_/g, ' ')}</span>
              <span
                className={`ml-2 shrink-0 font-medium ${
                  ready ? 'text-emerald-700' : 'text-slate-500'
                }`}
              >
                {ready ? 'Configured' : 'Pending'}
              </span>
            </div>
          ))}
        </div>
      ) : null}

      {metaCredentialBlocked ? (
        <div className="mb-3 rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
          <span className="font-semibold">Credential blocked: </span>
          Meta Graph API rejected media fetch (HTTP 401 / error 190). Refresh the access token and restart the API/worker before retrying.
        </div>
      ) : null}

      {notice ? (
        <div className="mb-3 rounded border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-800">
          {notice}
        </div>
      ) : null}

      {loading ? (
        <p className="text-xs text-slate-500">Loading WhatsApp status...</p>
      ) : error ? (
        <p className="text-xs text-rose-700">{error}</p>
      ) : caseId && messages.length === 0 ? (
        <p className="text-xs text-slate-500">No WhatsApp messages recorded for this case.</p>
      ) : caseId ? (
        <div className="divide-y divide-slate-100">
          {messages.map((m) => (
            <div key={m.id} className="py-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium text-slate-800">
                  {m.direction === 'outbound' ? 'Outbound' : 'Inbound'} ·{' '}
                  {m.flow_kind.replace(/_/g, ' ')}
                </span>
                <div className="flex items-center gap-1.5">
                  {m.message_blocked ? (
                    <span className="rounded border border-rose-200 bg-rose-50 px-1.5 py-0.5 text-[11px] font-medium text-rose-800">
                      Message blocked
                    </span>
                  ) : null}
                  <span className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[11px] font-medium text-slate-700">
                    {m.delivery_status}
                  </span>
                </div>
              </div>
              <p className="mt-1 text-slate-600">{m.body_preview || '(no text body)'}</p>
              <p className="mt-1 text-[11px] text-slate-500">
                {m.masked_counterparty ?? 'unknown'}
                {m.media_count > 0 ? ` · ${m.media_count} attachment(s)` : ''}
                {m.provider_message_sid ? ` · SID: ${m.provider_message_sid.slice(0, 14)}...` : ''}
                {m.error_code ? ` · disposition: ${m.error_code}` : ''}
                {m.created_at ? ` · ${new Date(m.created_at).toLocaleString()}` : ''}
              </p>

              {m.attachments && m.attachments.length > 0 ? (
                <div className="mt-2 space-y-2">
                  {m.attachments.map((att) => {
                    const isActivePreview = preview?.attachmentId === att.attachment_id
                    const statusLabel =
                      att.effective_status === 'VALIDATED'
                        ? 'Validated (private)'
                        : att.credential_blocked
                          ? `Credential blocked${att.http_status ? ` (${att.http_status}${att.meta_error_code ? `/${att.meta_error_code}` : ''})` : ''}`
                          : att.effective_status === 'FAILED_FETCH'
                            ? 'Fetch failed'
                            : att.effective_status === 'FAILED_UPLOAD'
                              ? 'Upload failed'
                              : 'Rejected'
                    const badgeClass =
                      att.effective_status === 'VALIDATED'
                        ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                        : att.credential_blocked
                          ? 'border-amber-200 bg-amber-50 text-amber-900'
                          : 'border-rose-200 bg-rose-50 text-rose-800'
                    return (
                      <div
                        key={att.attachment_id}
                        className="rounded border border-slate-200 bg-slate-50 p-2.5"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="min-w-0">
                            <span className="font-medium text-slate-900">{att.filename}</span>
                            <span className="ml-2 font-mono text-[11px] text-slate-500">
                              {att.verified_mime_type ?? att.declared_mime_type ?? 'unknown'}
                              {att.size_bytes > 0 ? ` · ${formatBytes(att.size_bytes)}` : ''}
                              {att.sha256_prefix ? ` · sha256:${att.sha256_prefix}` : ''}
                              {att.exif_stripped ? ' · EXIF stripped' : ''}
                            </span>
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className={`rounded border px-1.5 py-0.5 text-[11px] font-medium ${badgeClass}`}>
                              {statusLabel}
                            </span>
                            <span className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[11px] text-slate-600">
                              Unverified proof
                            </span>
                            <span className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[11px] text-slate-600">
                              Relevance: {att.semantic_relevance}
                            </span>
                            {att.message_blocked ? (
                              <span className="rounded border border-rose-200 bg-rose-50 px-1.5 py-0.5 text-[11px] font-medium text-rose-800">
                                Parent blocked
                              </span>
                            ) : null}
                          </div>
                        </div>

                        <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2">
                          <div className="text-[11px] text-slate-600">
                            <span className="font-mono">
                              Original: {att.original_status} · Retries: {att.retry_count}/{att.max_retries}
                            </span>
                            {att.provider_media_id ? (
                              <span className="ml-2 font-mono text-slate-500">
                                Media ID: {att.provider_media_id}
                              </span>
                            ) : null}
                            {att.rejection_reason ? (
                              <span className="mt-0.5 block text-slate-700">
                                {att.rejection_reason}
                              </span>
                            ) : null}
                          </div>
                          <div className="flex items-center gap-2">
                            {att.can_retry ? (
                              <button
                                type="button"
                                disabled={retryingId === att.attachment_id}
                                onClick={() => void handleRetryAttachment(att)}
                                className="rounded border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-50"
                              >
                                {retryingId === att.attachment_id ? 'Retrying...' : 'Retry fetch'}
                              </button>
                            ) : null}
                            {att.preview_available ? (
                              <button
                                type="button"
                                disabled={previewingId === att.attachment_id}
                                onClick={() => void handlePreviewAttachment(att)}
                                className="rounded border border-[#24586D] bg-[#24586D] px-2.5 py-1 text-[11px] font-medium text-white hover:opacity-90 disabled:opacity-50"
                              >
                                {previewingId === att.attachment_id ? 'Opening...' : 'Preview'}
                              </button>
                            ) : null}
                          </div>
                        </div>

                        {isActivePreview && preview ? (
                          <div className="mt-2 rounded border border-slate-200 bg-white p-2">
                            <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-600">
                              <span className="font-mono">
                                Signed preview · expires {new Date(preview.expiresAt).toLocaleTimeString()}
                              </span>
                              <div className="flex items-center gap-3">
                                <a
                                  href={preview.signedUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="font-medium text-[#24586D] underline"
                                >
                                  Open full image
                                </a>
                                <button
                                  type="button"
                                  onClick={() => setPreview(null)}
                                  className="text-slate-500 hover:text-slate-800"
                                >
                                  Close
                                </button>
                              </div>
                            </div>
                            {preview.mimeType.startsWith('image/') ? (
                              <img
                                src={preview.signedUrl}
                                alt={`Private preview of ${preview.filename}`}
                                className="max-h-72 w-auto rounded border border-slate-200 object-contain"
                              />
                            ) : (
                              <p className="text-[11px] text-slate-600">
                                Use the signed link above to inspect {preview.filename}.
                              </p>
                            )}
                          </div>
                        ) : null}
                      </div>
                    )
                  })}
                </div>
              ) : null}
            </div>
          ))}
        </div>
      ) : null}
    </section>
  )
}
