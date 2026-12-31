import React, { useEffect, useState } from 'react'
import { fetchStaffKnowledgeSources, retrieveStaffKnowledgeCitations } from '../api'
import type {
  DepartmentKnowledgeSearchResult,
  DepartmentKnowledgeSourceRecord,
} from '../types'

interface OfficerKnowledgeCitationsPanelProps {
  departmentId: string
}

export const OfficerKnowledgeCitationsPanel: React.FC<OfficerKnowledgeCitationsPanelProps> = ({
  departmentId,
}) => {
  const [sources, setSources] = useState<DepartmentKnowledgeSourceRecord[]>([])
  const [query, setQuery] = useState('')
  const [result, setResult] = useState<DepartmentKnowledgeSearchResult | null>(null)
  const [searching, setSearching] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    Promise.resolve(fetchStaffKnowledgeSources(departmentId))
      .then((res) => {
        if (!active) return
        setSources(res ?? [])
        setError(null)
      })
      .catch((err) => {
        if (!active) return
        setError(err instanceof Error ? err.message : 'Unable to load authorized knowledge sources.')
      })
    return () => {
      active = false
    }
  }, [departmentId])

  const handleRetrieve = async (e: React.FormEvent) => {
    e.preventDefault()
    if (query.trim().length < 2) return
    setSearching(true)
    setError(null)
    try {
      const res = await retrieveStaffKnowledgeCitations({
        department_id: departmentId,
        query: query.trim(),
        top_k: 4,
      })
      setResult(res)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Knowledge retrieval failed.')
    } finally {
      setSearching(false)
    }
  }

  return (
    <section className="ls-panel rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6 text-sm space-y-3">
      <div>
        <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
          Authorized Knowledge Sources &amp; Policy Citations ({sources.length})
        </h3>
        <p className="text-xs text-[var(--ls-muted)]">
          Scoped to your department and jurisdiction permissions. Unreliable or unavailable retrieval is flagged explicitly.
        </p>
      </div>

      {error && (
        <div className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-3 py-2 text-xs text-[var(--ls-state-danger-fg)]">
          {error}
        </div>
      )}

      {sources.length > 0 ? (
        <div className="flex flex-wrap gap-1.5 text-xs">
          {sources.map((s) => (
            <span
              key={s.id}
              className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2 py-0.5 text-[var(--ls-ink)]"
            >
              {s.title} (v{s.version} · {s.ingestion_status})
            </span>
          ))}
        </div>
      ) : (
        <p className="text-xs text-[var(--ls-muted)]">
          No department-indexed policy sources registered for this scope.
        </p>
      )}

      <form onSubmit={(e) => void handleRetrieve(e)} className="flex flex-wrap gap-2">
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search department SOPs, procedures, or SLA policy..."
          aria-label="Search department knowledge base"
          className="min-w-[240px] flex-1 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
        />
        <button
          type="submit"
          disabled={searching || query.trim().length < 2}
          className="rounded-lg bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
        >
          {searching ? 'Searching...' : 'Retrieve Citations'}
        </button>
      </form>

      {result && (
        <div className="space-y-2 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs">
          <div
            className={`font-medium ${result.reliable ? 'text-[var(--ls-state-success-fg)]' : 'text-[var(--ls-state-danger-fg)]'}`}
          >
            {result.notice}
          </div>
          {result.citations.map((c) => (
            <div
              key={c.chunk_id}
              className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-2.5 space-y-1"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold text-[var(--ls-ink)]">
                  {c.title} ({c.source_key} · v{c.version})
                </span>
                <span className="font-mono text-xs tabular-nums text-[var(--ls-muted)]">
                  Score {c.similarity_score.toFixed(2)} · {c.access_classification}
                </span>
              </div>
              <p className="text-xs text-[var(--ls-ink)]">{c.excerpt}</p>
            </div>
          ))}
        </div>
      )}
    </section>
  )
}
