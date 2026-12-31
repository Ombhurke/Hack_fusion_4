import React, { useCallback, useEffect, useState } from 'react'
import { Button, InlineNotice, StatusBadge } from '../../../components/ui'
import {
  activateFieldContactVersion,
  fetchActiveFieldContacts,
  fetchFieldContactVersions,
  fetchFieldworkReadiness,
  uploadFieldContactPreview,
  type FieldContactRecord,
  type FieldContactVersionSummary,
  type MailboxReadiness,
} from '../fieldworkApi'

interface FieldContactsPanelProps {
  departmentId: string
  departmentName: string
}

export const FieldContactsPanel: React.FC<FieldContactsPanelProps> = ({
  departmentId,
  departmentName,
}) => {
  const [versions, setVersions] = useState<FieldContactVersionSummary[]>([])
  const [contacts, setContacts] = useState<FieldContactRecord[]>([])
  const [readiness, setReadiness] = useState<MailboxReadiness | null>(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [displayName, setDisplayName] = useState(`${departmentName} Field Directory`)
  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<{
    version: FieldContactVersionSummary
    preview_rows: FieldContactRecord[]
  } | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [vs, cs, rd] = await Promise.all([
        fetchFieldContactVersions(departmentId),
        fetchActiveFieldContacts(departmentId),
        fetchFieldworkReadiness(),
      ])
      setVersions(vs)
      setContacts(cs)
      setReadiness(rd)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load field contacts.')
    } finally {
      setLoading(false)
    }
  }, [departmentId])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void load()
    }, 0)
    return () => {
      window.clearTimeout(timer)
    }
  }, [load])

  const handleUploadPreview = async () => {
    if (!selectedFile) return
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const res = await uploadFieldContactPreview({
        departmentId,
        displayName: displayName.trim() || `${departmentName} Field Directory`,
        file: selectedFile,
      })
      setPreview({ version: res.version, preview_rows: res.preview_rows })
      setNotice(
        `Parsed ${res.version.row_count} rows (${res.version.valid_contact_count} valid emails, ${res.version.invalid_row_count} invalid). Review mapping and activate when ready.`,
      )
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Upload preview failed.')
    } finally {
      setBusy(false)
    }
  }

  const handleActivate = async (versionId: string) => {
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const res = await activateFieldContactVersion(versionId)
      setNotice(
        `Activated directory with ${res.active_contacts} valid contacts (${res.superseded_versions} superseded, ${res.flagged_tasks} tasks flagged for recipient review).`,
      )
      setPreview(null)
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Activation failed.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="space-y-4 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--ls-divider)] pb-3">
        <div>
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
            Field Contact Directory
          </h3>
          <p className="mt-1 text-xs text-[var(--ls-muted)]">
            Upload arbitrary CSV or XLSX contact sheets (English, Marathi, or Hindi headers).
            Only an activated version is used for fieldwork outreach; citizen emails are never substituted.
          </p>
        </div>
        {readiness ? (
          <StatusBadge
            label={readiness.automated_send_ready ? 'Gmail sending ready' : 'Manual copy mode'}
            tone={readiness.automated_send_ready ? 'success' : 'warning'}
          />
        ) : null}
      </div>

      {readiness && !readiness.automated_send_ready ? (
        <InlineNotice tone="warning" description={readiness.note} />
      ) : null}
      {error ? <InlineNotice tone="danger" description={error} /> : null}
      {notice ? <InlineNotice tone="success" description={notice} /> : null}

      <div className="grid grid-cols-1 gap-3 md:grid-cols-[1fr_1fr_auto] md:items-end">
        <label className="block space-y-1 text-xs">
          <span className="font-medium text-[var(--ls-ink)]">Directory label</span>
          <input
            type="text"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            className="w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-2 text-xs text-[var(--ls-ink)]"
          />
        </label>
        <label className="block space-y-1 text-xs">
          <span className="font-medium text-[var(--ls-ink)]">Contact file (.csv or .xlsx)</span>
          <input
            type="file"
            accept=".csv,.tsv,.xlsx,.txt"
            onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
            className="w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
          />
        </label>
        <Button
          variant="primary"
          size="sm"
          disabled={!selectedFile || busy}
          onClick={() => void handleUploadPreview()}
        >
          {busy ? 'Parsing…' : 'Preview Upload'}
        </Button>
      </div>

      {preview ? (
        <div className="space-y-3 rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface-paper)] p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs text-[var(--ls-ink)]">
              <span className="font-medium">{preview.version.original_filename}</span>{' '}
              <span className="font-mono text-[var(--ls-muted)] tabular-nums">
                v{preview.version.version_number} · {preview.version.valid_contact_count} valid ·{' '}
                {preview.version.invalid_row_count} invalid · {preview.version.duplicate_count} dupes
                · {preview.version.conflict_count} conflicts
              </span>
            </div>
            <Button
              variant="primary"
              size="sm"
              disabled={busy || preview.version.valid_contact_count === 0}
              onClick={() => void handleActivate(preview.version.version_id)}
            >
              Activate Version Atomically
            </Button>
          </div>
          {preview.version.sheets_summary.map((sh) => (
            <div key={sh.sheet_name} className="space-y-1 text-[11px] text-[var(--ls-ink-secondary)]">
              <div>
                Sheet <span className="font-mono">{sh.sheet_name}</span>: {sh.row_count} rows · mapped{' '}
                {Object.entries(sh.mapping)
                  .map(([k, v]) => `${k} → ${v}`)
                  .join(', ') || 'none'}
              </div>
              {sh.uncertain.map((u, idx) => (
                <div key={idx} className="text-[var(--ls-state-warning-fg)]">
                  {u}
                </div>
              ))}
            </div>
          ))}
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="space-y-2">
          <div className="text-xs font-medium text-[var(--ls-ink)]">
            Active contacts{' '}
            <span className="font-mono text-[var(--ls-muted)] tabular-nums">({contacts.length})</span>
          </div>
          {loading ? (
            <p className="text-xs text-[var(--ls-muted)]">Loading contacts…</p>
          ) : contacts.length === 0 ? (
            <p className="text-xs text-[var(--ls-muted)]">
              No active field contact directory uploaded yet.
            </p>
          ) : (
            <div className="max-h-60 overflow-y-auto rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)]">
              <table className="w-full text-left text-[11px]">
                <thead className="border-b border-[var(--ls-divider)] bg-[var(--ls-surface-paper)] text-[var(--ls-muted)]">
                  <tr>
                    <th className="px-3 py-2 font-medium">Name / Team</th>
                    <th className="px-3 py-2 font-medium">Email</th>
                    <th className="px-3 py-2 font-medium">Source</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--ls-divider)]">
                  {contacts.slice(0, 50).map((c) => (
                    <tr key={c.id}>
                      <td className="px-3 py-2 text-[var(--ls-ink)]">
                        <div>{c.full_name || '—'}</div>
                        <div className="text-[var(--ls-muted)]">
                          {[c.designation, c.field_team, c.zone_or_ward].filter(Boolean).join(' · ')}
                        </div>
                      </td>
                      <td className="px-3 py-2 font-mono text-[var(--ls-ink-secondary)]">
                        {c.email || '—'}
                      </td>
                      <td className="px-3 py-2 font-mono text-[var(--ls-muted)] tabular-nums">
                        {c.sheet_name}:r{c.row_number}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="space-y-2">
          <div className="text-xs font-medium text-[var(--ls-ink)]">Version history</div>
          {versions.length === 0 ? (
            <p className="text-xs text-[var(--ls-muted)]">No uploaded versions yet.</p>
          ) : (
            <ul className="divide-y divide-[var(--ls-divider)] rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)]">
              {versions.map((v) => (
                <li key={v.version_id} className="flex items-center justify-between gap-2 px-3 py-2 text-xs">
                  <div className="min-w-0">
                    <div className="truncate font-medium text-[var(--ls-ink)]">
                      {v.original_filename}
                    </div>
                    <div className="font-mono text-[11px] text-[var(--ls-muted)] tabular-nums">
                      v{v.version_number} · {v.valid_contact_count} valid · +
                      {v.diff_summary.added_count ?? 0}/-{v.diff_summary.removed_count ?? 0}/~
                      {v.diff_summary.changed_count ?? 0}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <StatusBadge
                      label={v.status}
                      tone={
                        v.status === 'active'
                          ? 'success'
                          : v.status === 'preview'
                            ? 'info'
                            : 'neutral'
                      }
                    />
                    {v.status === 'preview' && v.valid_contact_count > 0 ? (
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={busy}
                        onClick={() => void handleActivate(v.version_id)}
                      >
                        Activate
                      </Button>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </section>
  )
}
