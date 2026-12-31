/**
 * Safe, zero-dependency React Markdown renderer for officer AI replies.
 * Renders headings, bold/italic, inline code chips, lists, rules, and tables as pure JSX
 * (never uses dangerouslySetInnerHTML so untrusted grievance text cannot inject HTML/JS).
 */

import type { ReactNode } from 'react'

interface AssistantMarkdownProps {
  content: string
}

const INLINE_TOKEN_RE = /(\*\*[^*\n]+\*\*|`[^`\n]+`|\*[^*\n]+\*)/g

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const parts = text.split(INLINE_TOKEN_RE)
  return parts.map((part, idx) => {
    const key = `${keyPrefix}-${idx}`
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return (
        <strong key={key} className="font-semibold text-[var(--ls-ink)]">
          {part.slice(2, -2)}
        </strong>
      )
    }
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
      const code = part.slice(1, -1)
      const isBadgeTone =
        code === 'SYNTHETIC_DEMO' || code === 'INSUFFICIENT_DATA' || code === 'LIVE_OPERATIONAL'
      return (
        <code
          key={key}
          className={
            isBadgeTone
              ? 'mx-0.5 inline-block rounded-md border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-1.5 py-0 font-mono text-[11px] font-semibold text-[var(--ls-state-warning-fg)]'
              : 'mx-0.5 inline-block rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-1.5 py-0 font-mono text-[12px] text-[var(--ls-ink)]'
          }
        >
          {code}
        </code>
      )
    }
    if (part.startsWith('*') && part.endsWith('*') && part.length > 2) {
      return (
        <em key={key} className="italic text-[var(--ls-ink-secondary)]">
          {part.slice(1, -1)}
        </em>
      )
    }
    return part
  })
}

function isTableRow(line: string): boolean {
  const trimmed = line.trim()
  return trimmed.startsWith('|') && trimmed.endsWith('|') && trimmed.length > 2
}

function isTableDivider(line: string): boolean {
  const trimmed = line.trim()
  return /^\|[\s:|-]+\|$/.test(trimmed)
}

function parseTableCells(line: string): string[] {
  return line
    .trim()
    .slice(1, -1)
    .split('|')
    .map((cell) => cell.trim())
}

export function AssistantMarkdown({ content }: AssistantMarkdownProps) {
  const lines = content.replace(/\r\n/g, '\n').split('\n')
  const blocks: ReactNode[] = []
  let i = 0

  while (i < lines.length) {
    const raw = lines[i]
    const trimmed = raw.trim()

    if (!trimmed) {
      i += 1
      continue
    }

    // Horizontal rule
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      blocks.push(<hr key={`hr-${i}`} className="my-2 border-[var(--ls-divider)]" />)
      i += 1
      continue
    }

    // Headings (# .. ####)
    const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/)
    if (headingMatch) {
      const level = headingMatch[1].length
      const headingText = headingMatch[2]
      const cls =
        level === 1
          ? 'pt-2 text-base font-semibold text-[var(--ls-ink)]'
          : level === 2
            ? 'pt-1.5 text-[15px] font-semibold text-[var(--ls-ink)]'
            : 'pt-1 text-[13.5px] font-semibold tracking-tight text-[var(--ls-ink)]'
      blocks.push(
        <h4 key={`h-${i}`} className={cls}>
          {renderInline(headingText, `h-${i}`)}
        </h4>,
      )
      i += 1
      continue
    }

    // Markdown table
    if (isTableRow(trimmed) && i + 1 < lines.length && isTableDivider(lines[i + 1])) {
      const headers = parseTableCells(trimmed)
      i += 2
      const rows: string[][] = []
      while (i < lines.length && isTableRow(lines[i].trim())) {
        rows.push(parseTableCells(lines[i].trim()))
        i += 1
      }
      blocks.push(
        <div
          key={`tbl-${i}`}
          className="overflow-x-auto rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)]"
        >
          <table className="w-full border-collapse text-left text-[12.5px]">
            <thead>
              <tr className="border-b border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]">
                {headers.map((h, hIdx) => (
                  <th key={hIdx} className="px-3 py-2 font-semibold text-[var(--ls-ink)]">
                    {renderInline(h, `th-${i}-${hIdx}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, rIdx) => (
                <tr
                  key={rIdx}
                  className="border-b border-[var(--ls-divider)] last:border-b-0 hover:bg-[var(--ls-surface-subtle)]/50"
                >
                  {r.map((cell, cIdx) => (
                    <td key={cIdx} className="px-3 py-1.5 align-top text-[var(--ls-ink-secondary)]">
                      {renderInline(cell, `td-${i}-${rIdx}-${cIdx}`)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      )
      continue
    }

    // Bullet list (* or - with optional indentation)
    if (/^\s*[-*•]\s+/.test(raw)) {
      const items: { indent: number; text: string }[] = []
      while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) {
        const line = lines[i]
        const leadSpaces = line.match(/^\s*/)?.[0].length ?? 0
        items.push({
          indent: leadSpaces >= 2 ? 1 : 0,
          text: line.replace(/^\s*[-*•]\s+/, '').trim(),
        })
        i += 1
      }
      blocks.push(
        <ul key={`ul-${i}`} className="space-y-1 pl-4 text-[13.5px] leading-relaxed">
          {items.map((item, idx) => (
            <li
              key={idx}
              className={`list-disc text-[var(--ls-ink)] marker:text-[var(--ls-muted)] ${
                item.indent > 0 ? 'ml-4 list-[circle]' : ''
              }`}
            >
              {renderInline(item.text, `li-${i}-${idx}`)}
            </li>
          ))}
        </ul>,
      )
      continue
    }

    // Numbered list
    if (/^\s*\d+\.\s+/.test(raw)) {
      const items: string[] = []
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, '').trim())
        i += 1
      }
      blocks.push(
        <ol key={`ol-${i}`} className="list-decimal space-y-1 pl-5 text-[13.5px] leading-relaxed">
          {items.map((item, idx) => (
            <li key={idx} className="text-[var(--ls-ink)] marker:text-[var(--ls-muted)]">
              {renderInline(item, `oli-${i}-${idx}`)}
            </li>
          ))}
        </ol>,
      )
      continue
    }

    // Blockquote
    if (trimmed.startsWith('>')) {
      const quoteLines: string[] = []
      while (i < lines.length && lines[i].trim().startsWith('>')) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ''))
        i += 1
      }
      blocks.push(
        <blockquote
          key={`bq-${i}`}
          className="rounded-r-md border-l-2 border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3 py-1.5 text-[12.5px] text-[var(--ls-state-warning-fg)]"
        >
          {renderInline(quoteLines.join(' '), `bq-${i}`)}
        </blockquote>,
      )
      continue
    }

    // Paragraph (join contiguous non-structural lines)
    const paraLines: string[] = []
    while (
      i < lines.length &&
      lines[i].trim() !== '' &&
      !/^(#{1,4}\s+|[-*•]\s+|\d+\.\s+|>\s?|(-{3,}|\*{3,}|_{3,})$)/.test(lines[i].trim()) &&
      !isTableRow(lines[i].trim())
    ) {
      paraLines.push(lines[i].trim())
      i += 1
    }
    blocks.push(
      <p key={`p-${i}`} className="text-[13.5px] leading-relaxed text-[var(--ls-ink)]">
        {renderInline(paraLines.join(' '), `p-${i}`)}
      </p>,
    )
  }

  return <div className="space-y-2.5">{blocks}</div>
}
