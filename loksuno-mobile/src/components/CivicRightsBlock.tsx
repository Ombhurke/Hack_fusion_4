import React, { useState } from 'react'
import { Scale } from 'lucide-react'
import { lookupCivicRights } from '../lib/api'
import { getStrings } from '../lib/i18n'
import type { CivicRightsResponse, LanguageCode } from '../types'

interface CivicRightsBlockProps {
  locale: LanguageCode
  compact?: boolean
  report: {
    title?: string
    description?: string
    category_id?: string | null
    category_name?: string | null
    subcategory?: string | null
    department_name?: string | null
    taluka_name?: string | null
    locality?: string | null
    sla_days?: number | null
    tracking_ref?: string | null
  }
}

export const CivicRightsBlock: React.FC<CivicRightsBlockProps> = ({
  locale,
  compact = false,
  report,
}) => {
  const s = getStrings(locale)
  const [open, setOpen] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [data, setData] = useState<CivicRightsResponse | null>(null)

  const load = async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await lookupCivicRights({ ...report, locale })
      setData(res)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load civic rights.')
    } finally {
      setLoading(false)
    }
  }

  const toggle = () => {
    if (!open) {
      setOpen(true)
      if (!data || data.locale !== locale) {
        void load()
      }
      return
    }
    setOpen(false)
  }

  const safeHref = (raw: string) => {
    try {
      const u = new URL(raw)
      return u.protocol === 'https:' ? u.toString() : null
    } catch {
      return null
    }
  }

  return (
    <div
      className={`rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]/70 ${
        compact ? 'px-3 py-2' : 'p-3'
      }`}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2 text-xs text-[var(--ls-muted)]">
          <Scale className="h-4 w-4 shrink-0" strokeWidth={1.5} />
          <span className="line-clamp-2">{s.rightsPrompt}</span>
        </div>
        <button
          type="button"
          onClick={toggle}
          aria-expanded={open}
          className="min-h-9 shrink-0 rounded-md border border-[var(--ls-divider)] bg-white px-3 text-xs font-medium text-[var(--ls-brand)] transition-colors hover:bg-[var(--ls-hover)]"
        >
          {open ? s.rightsHide : s.rightsBtn}
        </button>
      </div>

      {open ? (
        <div className="mt-3 space-y-3 border-t border-[var(--ls-divider)] pt-3 text-xs text-[var(--ls-ink)]">
          {loading ? (
            <p className="text-[var(--ls-muted)]">Checking applicable civic laws...</p>
          ) : error ? (
            <div className="flex items-center justify-between gap-2 rounded-md border border-[var(--ls-danger-border)] bg-[var(--ls-danger-bg)] px-3 py-2 text-[var(--ls-danger-fg)]">
              <span>{error}</span>
              <button
                type="button"
                onClick={() => void load()}
                className="rounded border border-current bg-white px-2 py-1 text-xs font-medium"
              >
                Retry
              </button>
            </div>
          ) : data ? (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h4 className="font-medium text-[var(--ls-ink)]">{s.rightsHeading}</h4>
                <span className="rounded border border-[var(--ls-divider)] bg-white px-2 py-0.5 text-[11px] text-[var(--ls-muted)]">
                  {data.source_mode === 'olostep_live'
                    ? 'Olostep live'
                    : data.source_mode === 'olostep_cached'
                      ? 'Olostep cached'
                      : 'Statutory ref'}
                </span>
              </div>
              <p className="text-[13px] leading-relaxed text-[var(--ls-ink)]">
                {data.summary_paragraph}
              </p>
              {data.laws_cited.length > 0 ? (
                <div className="space-y-1">
                  <p className="text-[11px] font-medium text-[var(--ls-muted)]">{s.rightsLaws}</p>
                  <ul className="space-y-1">
                    {data.laws_cited.map((l, i) => (
                      <li
                        key={`${i}-${l.act_name}`}
                        className="rounded border border-[var(--ls-divider)] bg-white px-2.5 py-1.5"
                      >
                        <div className="font-medium">{l.act_name}</div>
                        <div className="text-[11px] text-[var(--ls-muted)]">
                          {l.article_or_section}
                        </div>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
              {data.key_rights.length > 0 ? (
                <div className="space-y-1">
                  <p className="text-[11px] font-medium text-[var(--ls-muted)]">{s.rightsKey}</p>
                  <ul className="list-disc space-y-1 pl-4">
                    {data.key_rights.map((r, i) => (
                      <li key={i}>{r}</li>
                    ))}
                  </ul>
                </div>
              ) : null}
              {data.things_to_know.length > 0 ? (
                <div className="space-y-1">
                  <p className="text-[11px] font-medium text-[var(--ls-muted)]">{s.rightsNote}</p>
                  <ul className="list-disc space-y-1 pl-4">
                    {data.things_to_know.map((r, i) => (
                      <li key={i}>{r}</li>
                    ))}
                  </ul>
                </div>
              ) : null}
              {data.sources.length > 0 ? (
                <div className="flex flex-wrap gap-2">
                  {data.sources.map((src) => {
                    const href = safeHref(src.url)
                    if (!href) return null
                    return (
                      <a
                        key={src.url}
                        href={href}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="rounded border border-[var(--ls-divider)] bg-white px-2 py-0.5 text-[11px] font-medium text-[var(--ls-brand)]"
                      >
                        {src.domain}
                      </a>
                    )
                  })}
                </div>
              ) : null}
              <p className="text-[11px] text-[var(--ls-muted)]">{data.disclaimer}</p>
            </>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
