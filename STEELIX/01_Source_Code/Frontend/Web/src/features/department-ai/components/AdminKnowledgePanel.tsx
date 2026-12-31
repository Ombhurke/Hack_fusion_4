import React, { useEffect, useRef, useState } from 'react'
import {
  createAdminKnowledgeSource,
  deleteAdminKnowledgeSource,
  fetchAdminKnowledgeSources,
  ingestKnowledgeUpload,
  type KnowledgeUploadPreviewResponse,
  previewKnowledgeUpload,
  reindexAdminKnowledgeSources,
  revokeAdminKnowledgeSource,
  updateAdminKnowledgeSource,
} from '../api'
import type {
  DepartmentKnowledgeSourceRecord,
  JurisdictionReferenceOption,
  KnowledgeAccessClass,
  KnowledgeSourceType,
} from '../types'

interface AdminKnowledgePanelProps {
  departmentId: string
  jurisdictions: JurisdictionReferenceOption[]
}

const INGEST_BADGE: Record<DepartmentKnowledgeSourceRecord['ingestion_status'], string> = {
  indexed: 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]',
  pending: 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]',
  stale: 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]',
  failed_provider: 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]',
  revoked: 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]',
  deleted: 'border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)]',
}

export const AdminKnowledgePanel: React.FC<AdminKnowledgePanelProps> = ({
  departmentId,
  jurisdictions,
}) => {
  const [sources, setSources] = useState<DepartmentKnowledgeSourceRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [sourceKey, setSourceKey] = useState('')
  const [title, setTitle] = useState('')
  const [sourceType, setSourceType] = useState<KnowledgeSourceType>('procedure')
  const [accessClass, setAccessClass] = useState<KnowledgeAccessClass>('department_private')
  const [jurisdictionId, setJurisdictionId] = useState('')
  const [crossDeptReadable, setCrossDeptReadable] = useState(false)
  const [contentBody, setContentBody] = useState('')

  const [editing, setEditing] = useState<DepartmentKnowledgeSourceRecord | null>(null)
  const [editTitle, setEditTitle] = useState('')
  const [editContent, setEditContent] = useState('')

  const [uploadFile, setUploadFile] = useState<File | null>(null)
  const [uploadPreview, setUploadPreview] = useState<KnowledgeUploadPreviewResponse | null>(null)
  const [uploadEdited, setUploadEdited] = useState(false)
  const [dragging, setDragging] = useState(false)
  const uploadSeqRef = useRef(0)

  const handleSelectUploadFile = async (file: File | null) => {
    if (!file) return
    const allowed = ['.txt', '.md', '.csv', '.pdf', '.docx']
    const lower = file.name.toLowerCase()
    if (!allowed.some((ext) => lower.endsWith(ext))) {
      setError('Unsupported file format. Allowed: .txt, .md, .csv, .pdf, .docx.')
      return
    }
    if (file.size > 5 * 1024 * 1024) {
      setError('File exceeds 5 MB upload limit.')
      return
    }
    const reqSeq = ++uploadSeqRef.current
    setBusy(true)
    setError(null)
    setNotice(null)
    setUploadFile(file)
    setUploadEdited(false)
    try {
      const preview = await previewKnowledgeUpload(file)
      if (uploadSeqRef.current !== reqSeq) return
      setUploadPreview(preview)
      const baseName = file.name.replace(/\.[^.]+$/, '')
      if (!sourceKey.trim()) {
        setSourceKey(
          baseName
            .toLowerCase()
            .replace(/[^a-z0-9]+/g, '-')
            .replace(/^-|-$/g, '')
            .slice(0, 48),
        )
      }
      if (!title.trim()) {
        setTitle(baseName.replace(/[-_]+/g, ' ').trim())
      }
      setContentBody(preview.extracted_text_preview)
      setNotice(
        preview.truncated
          ? `Extracted ${preview.char_count} characters (showing first 4,000 for review). Full file will be indexed on upload unless you edit the preview text.`
          : `Extracted ${preview.char_count} characters from ${preview.filename}. Review metadata and click "Upload & Index Full Document".`,
      )
    } catch (err) {
      if (uploadSeqRef.current !== reqSeq) return
      setUploadFile(null)
      setUploadPreview(null)
      setError(err instanceof Error ? err.message : 'Unable to extract document preview.')
    } finally {
      if (uploadSeqRef.current === reqSeq) {
        setBusy(false)
      }
    }
  }

  const handleIngestUpload = async () => {
    if (!uploadFile || !sourceKey.trim() || !title.trim()) {
      setError('Select a file and provide both source key and title before indexing.')
      return
    }
    if (uploadEdited && !contentBody.trim()) {
      setError(
        'Corrected document text cannot be blank. Restore extracted text or cancel the edit before indexing.',
      )
      return
    }
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const form = new FormData()
      form.append('file', uploadFile)
      form.append('department_id', departmentId)
      form.append('source_key', sourceKey.trim().toLowerCase())
      form.append('title', title.trim())
      form.append('source_type', sourceType)
      form.append('access_classification', accessClass)
      if (jurisdictionId) form.append('jurisdiction_id', jurisdictionId)
      form.append('cross_department_readable', String(crossDeptReadable))
      if (uploadEdited) {
        form.append('corrected_text', contentBody.trim())
      }
      const created = await ingestKnowledgeUpload(form)
      setSources((prev) => [created, ...prev])
      setUploadFile(null)
      setUploadPreview(null)
      setUploadEdited(false)
      setSourceKey('')
      setTitle('')
      setContentBody('')
      setNotice(
        created.ingestion_status === 'indexed'
          ? `Uploaded & indexed "${created.title}" (${created.chunk_count} chunk(s), ${created.embedding_model}).`
          : `Uploaded "${created.title}" with status ${created.ingestion_status}: ${created.last_error_detail ?? 'indexing pending'}.`,
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Document ingestion failed.')
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    let active = true
    Promise.resolve(fetchAdminKnowledgeSources(departmentId))
      .then((res) => {
        if (!active) return
        setSources(res ?? [])
        setError(null)
      })
      .catch((err) => {
        if (!active) return
        setError(err instanceof Error ? err.message : 'Unable to load department knowledge sources.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [departmentId])

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!sourceKey.trim() || !title.trim() || contentBody.trim().length < 10) {
      setError('Provide source key, title, and at least 10 characters of content.')
      return
    }
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const created = await createAdminKnowledgeSource({
        department_id: departmentId,
        jurisdiction_id: jurisdictionId || null,
        source_key: sourceKey.trim().toLowerCase(),
        title: title.trim(),
        source_type: sourceType,
        content_body: contentBody.trim(),
        access_classification: accessClass,
        cross_department_readable: crossDeptReadable,
      })
      setSources((prev) => [created, ...prev])
      setSourceKey('')
      setTitle('')
      setContentBody('')
      setNotice(
        created.ingestion_status === 'indexed'
          ? `Indexed "${created.title}" (${created.chunk_count} chunk(s), ${created.embedding_model}).`
          : `Saved "${created.title}" with status ${created.ingestion_status}: ${created.last_error_detail ?? 'embedding pending'}.`,
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to create knowledge source.')
    } finally {
      setBusy(false)
    }
  }

  const handleReindexAll = async () => {
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const res = await reindexAdminKnowledgeSources(departmentId)
      setSources(res.sources)
      setNotice(
        `Reindexed ${res.indexed_sources}/${res.processed_sources} source(s)` +
          (res.failed_sources > 0 ? ` (${res.failed_sources} failed provider)` : '.'),
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Reindex failed.')
    } finally {
      setBusy(false)
    }
  }

  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!editing) return
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const updated = await updateAdminKnowledgeSource(editing.id, {
        expected_version: editing.version,
        title: editTitle.trim(),
        content_body: editContent.trim(),
      })
      setSources((prev) => prev.map((s) => (s.id === updated.id ? updated : s)))
      setEditing(null)
      setNotice(`Updated "${updated.title}" to v${updated.version} (${updated.ingestion_status}).`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Update failed (possible version conflict).')
    } finally {
      setBusy(false)
    }
  }

  const handleRevoke = async (sourceId: string) => {
    setBusy(true)
    setError(null)
    try {
      const updated = await revokeAdminKnowledgeSource(sourceId)
      setSources((prev) => prev.map((s) => (s.id === updated.id ? updated : s)))
      setNotice(`Revoked access and purged index chunks for "${updated.title}".`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Revocation failed.')
    } finally {
      setBusy(false)
    }
  }

  const handleDelete = async (sourceId: string) => {
    setBusy(true)
    setError(null)
    try {
      await deleteAdminKnowledgeSource(sourceId)
      setSources((prev) => prev.filter((s) => s.id !== sourceId))
      setNotice('Deleted knowledge source and propagated removal to index chunks.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Deletion failed.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-border)] pb-3">
        <div>
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
            Department Knowledge Sources &amp; RAG Index
          </h3>
          <p className="text-xs text-[var(--ls-muted)]">
            Manage approved SOPs, circulars, and policies indexed per department and jurisdiction.
          </p>
        </div>
        <button
          type="button"
          disabled={busy}
          onClick={() => void handleReindexAll()}
          className="rounded border border-[var(--ls-heading)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-semibold text-[var(--ls-heading)] hover:bg-[var(--ls-surface-subtle)] disabled:opacity-50"
        >
          Reindex Active Sources
        </button>
      </div>

      {error && (
        <div className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-3 py-2 text-xs text-[var(--ls-state-danger-fg)]">
          {error}
        </div>
      )}
      {notice && (
        <div className="rounded border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-3 py-2 text-xs text-[var(--ls-state-success-fg)]">
          {notice}
        </div>
      )}

      <form
        onSubmit={(e) => void handleCreate(e)}
        className="space-y-3 rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] p-3.5"
      >
        <div className="text-xs font-semibold text-[var(--ls-ink)]">Add Approved Knowledge Source</div>
        <div
          onDragOver={(e) => {
            e.preventDefault()
            setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault()
            setDragging(false)
            void handleSelectUploadFile(e.dataTransfer.files?.[0] ?? null)
          }}
          className={`flex flex-wrap items-center justify-between gap-2 rounded-md border border-dashed px-3 py-2.5 text-xs transition-colors ${
            dragging ? 'border-[var(--ls-brand)] bg-[var(--ls-state-info-bg)]' : 'border-[var(--ls-border-strong)] bg-[var(--ls-surface-subtle)]'
          }`}
        >
          <div className="text-[var(--ls-muted)]">
            {uploadPreview && uploadFile ? (
              <span>
                <strong className="text-[var(--ls-ink)]">{uploadPreview.filename}</strong> ·{' '}
                {uploadPreview.format.toUpperCase()} · {(uploadPreview.byte_size / 1024).toFixed(1)}{' '}
                KB · {uploadPreview.char_count} chars
                {uploadPreview.truncated && !uploadEdited ? ' (full file queued for indexing)' : ''}
              </span>
            ) : (
              <span>
                Drop a .txt, .md, .csv, .pdf, or .docx document (max 5 MB) to extract and review.
              </span>
            )}
          </div>
          <label className="cursor-pointer rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]">
            Choose file
            <input
              type="file"
              accept=".txt,.md,.csv,.pdf,.docx"
              className="sr-only"
              onChange={(e) => void handleSelectUploadFile(e.target.files?.[0] ?? null)}
            />
          </label>
        </div>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          <input
            type="text"
            value={sourceKey}
            onChange={(e) => setSourceKey(e.target.value)}
            placeholder="source-key (e.g. water-leak-sop)"
            aria-label="Knowledge source key"
            className="rounded border border-[var(--ls-border-strong)] px-2.5 py-1.5 font-mono text-xs"
          />
          <input
            type="text"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Document title"
            aria-label="Knowledge source title"
            className="rounded border border-[var(--ls-border-strong)] px-2.5 py-1.5 text-xs sm:col-span-2"
          />
        </div>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          <select
            value={sourceType}
            onChange={(e) => setSourceType(e.target.value as KnowledgeSourceType)}
            aria-label="Source type"
            className="rounded border border-[var(--ls-border-strong)] px-2.5 py-1.5 text-xs"
          >
            <option value="procedure">Procedure / SOP</option>
            <option value="policy">Department Policy</option>
            <option value="circular">Official Circular</option>
            <option value="sla_rule">SLA Rule</option>
            <option value="faq">Operational FAQ</option>
          </select>
          <select
            value={accessClass}
            onChange={(e) => setAccessClass(e.target.value as KnowledgeAccessClass)}
            aria-label="Access classification"
            className="rounded border border-[var(--ls-border-strong)] px-2.5 py-1.5 text-xs"
          >
            <option value="department_private">Department Private</option>
            <option value="restricted_internal">Restricted Internal</option>
            <option value="public_policy">Public Policy Reference</option>
          </select>
          <select
            value={jurisdictionId}
            onChange={(e) => setJurisdictionId(e.target.value)}
            aria-label="Jurisdiction scope"
            className="rounded border border-[var(--ls-border-strong)] px-2.5 py-1.5 text-xs"
          >
            <option value="">All department jurisdictions</option>
            {jurisdictions.map((j) => (
              <option key={j.id} value={j.id}>
                {j.name}
              </option>
            ))}
          </select>
        </div>
        <label className="flex items-center gap-2 text-xs text-[var(--ls-ink)]">
          <input
            type="checkbox"
            checked={crossDeptReadable}
            onChange={(e) => setCrossDeptReadable(e.target.checked)}
          />
          Allow read access from other departments
        </label>
        <textarea
          rows={4}
          value={contentBody}
          onChange={(e) => {
            setContentBody(e.target.value)
            if (uploadPreview) setUploadEdited(true)
          }}
          placeholder="Approved procedure steps, escalation rules, or circular guidance..."
          aria-label="Knowledge content body"
          className="w-full rounded border border-[var(--ls-border-strong)] p-2.5 text-xs"
        />
        <div className="flex flex-wrap items-center gap-2">
          {uploadFile ? (
            <>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleIngestUpload()}
                className="rounded bg-[var(--ls-heading)] px-3 py-1.5 text-xs font-semibold text-[var(--ls-on-brand)] hover:opacity-90 disabled:opacity-50"
              >
                Upload &amp; Index Full Document
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  setUploadFile(null)
                  setUploadPreview(null)
                  setUploadEdited(false)
                }}
                className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)]"
              >
                Clear file
              </button>
            </>
          ) : (
            <button
              type="submit"
              disabled={busy}
              className="rounded bg-[var(--ls-heading)] px-3 py-1.5 text-xs font-semibold text-[var(--ls-on-brand)] hover:opacity-90 disabled:opacity-50"
            >
              Save &amp; Index Knowledge
            </button>
          )}
        </div>
      </form>

      {editing && (
        <form
          onSubmit={(e) => void handleSaveEdit(e)}
          className="space-y-2 rounded border border-[var(--ls-heading)] bg-[var(--ls-surface-subtle)] p-3 text-xs"
        >
          <div className="font-semibold text-[var(--ls-ink)]">
            Edit Source v{editing.version}: {editing.source_key}
          </div>
          <input
            type="text"
            value={editTitle}
            onChange={(e) => setEditTitle(e.target.value)}
            aria-label="Edit source title"
            className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
          />
          <textarea
            rows={4}
            value={editContent}
            onChange={(e) => setEditContent(e.target.value)}
            aria-label="Edit source content"
            className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] p-2"
          />
          <div className="flex gap-2">
            <button
              type="submit"
              disabled={busy}
              className="rounded bg-[var(--ls-heading)] px-3 py-1 font-semibold text-[var(--ls-on-brand)]"
            >
              Save New Revision
            </button>
            <button
              type="button"
              onClick={() => setEditing(null)}
              className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1"
            >
              Cancel
            </button>
          </div>
        </form>
      )}

      {loading ? (
        <p className="text-xs text-[var(--ls-muted)]">Loading knowledge index...</p>
      ) : sources.length === 0 ? (
        <p className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] p-3 text-xs text-[var(--ls-muted)]">
          No department knowledge sources registered yet.
        </p>
      ) : (
        <div className="space-y-2">
          {sources.map((src) => (
            <div
              key={src.id}
              className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] p-3 text-xs space-y-1.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="font-semibold text-[var(--ls-ink)]">{src.title}</span>{' '}
                  <code className="font-mono text-[11px] text-[var(--ls-ink-secondary)]">
                    {src.source_key} · v{src.version}
                  </code>
                </div>
                <span
                  className={`rounded border px-2 py-0.5 text-[11px] font-semibold uppercase ${INGEST_BADGE[src.ingestion_status]}`}
                >
                  {src.ingestion_status}
                </span>
              </div>
              <div className="text-[11px] text-[var(--ls-muted)]">
                Class: {src.access_classification} · Chunks: {src.chunk_count} · Model:{' '}
                {src.embedding_model ?? 'unindexed'}
                {src.embedding_version ? ` (${src.embedding_version})` : ''}
              </div>
              {src.last_error_detail && (
                <div className="text-[11px] text-[var(--ls-state-danger-fg)]">
                  Indexing error: {src.last_error_detail}
                </div>
              )}
              <div className="flex flex-wrap gap-2 pt-1">
                {src.is_active && (
                  <button
                    type="button"
                    onClick={() => {
                      setEditing(src)
                      setEditTitle(src.title)
                      setEditContent(src.content_body)
                    }}
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium"
                  >
                    Edit
                  </button>
                )}
                {src.is_active && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleRevoke(src.id)}
                    className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-state-danger-fg)]"
                  >
                    Revoke Access
                  </button>
                )}
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleDelete(src.id)}
                  className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] text-[var(--ls-ink-secondary)]"
                >
                  Delete
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  )
}
