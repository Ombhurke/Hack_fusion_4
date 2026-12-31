import React from 'react'

interface SafeMarkdownTextProps {
  text: string
  className?: string
}

/**
 * Lightweight, zero-HTML Markdown renderer for sanitized AI briefings and decisions.
 * Supports headings (#/##/###), bullet/numbered lists, **bold**, and `inline code`.
 * Never uses dangerouslySetInnerHTML.
 */
function renderInline(line: string, keyPrefix: string): React.ReactNode[] {
  const tokens: React.ReactNode[] = []
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g
  let lastIndex = 0
  let match: RegExpExecArray | null
  let idx = 0

  while ((match = pattern.exec(line)) !== null) {
    if (match.index > lastIndex) {
      tokens.push(line.slice(lastIndex, match.index))
    }
    const raw = match[0]
    if (raw.startsWith('**') && raw.endsWith('**')) {
      tokens.push(
        <strong key={`${keyPrefix}-b-${idx}`} className="font-semibold text-[var(--ls-ink)]">
          {raw.slice(2, -2)}
        </strong>,
      )
    } else if (raw.startsWith('`') && raw.endsWith('`')) {
      tokens.push(
        <code
          key={`${keyPrefix}-c-${idx}`}
          className="rounded bg-[var(--ls-surface-subtle)] px-1 py-0.5 font-mono text-[10.5px] text-[var(--ls-ink)]"
        >
          {raw.slice(1, -1)}
        </code>,
      )
    }
    lastIndex = match.index + raw.length
    idx += 1
  }

  if (lastIndex < line.length) {
    tokens.push(line.slice(lastIndex))
  }
  return tokens
}

export const SafeMarkdownText: React.FC<SafeMarkdownTextProps> = ({ text, className = '' }) => {
  const lines = text.replace(/\r\n/g, '\n').split('\n')
  const blocks: React.ReactNode[] = []
  let listItems: React.ReactNode[] = []
  let listOrdered = false

  const flushList = (keyIdx: number) => {
    if (listItems.length === 0) return
    if (listOrdered) {
      blocks.push(
        <ol key={`ol-${keyIdx}`} className="list-decimal space-y-1 pl-4 text-xs leading-relaxed">
          {listItems}
        </ol>,
      )
    } else {
      blocks.push(
        <ul key={`ul-${keyIdx}`} className="list-disc space-y-1 pl-4 text-xs leading-relaxed">
          {listItems}
        </ul>,
      )
    }
    listItems = []
  }

  lines.forEach((rawLine, idx) => {
    const trimmed = rawLine.trim()
    if (!trimmed) {
      flushList(idx)
      return
    }

    const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/)
    if (headingMatch) {
      flushList(idx)
      const level = headingMatch[1].length
      blocks.push(
        <div
          key={`h-${idx}`}
          className={
            level <= 2
              ? 'pt-1 text-xs font-semibold text-[var(--ls-ink)]'
              : 'pt-0.5 text-[11px] font-semibold text-[var(--ls-ink)]'
          }
        >
          {renderInline(headingMatch[2], `h-${idx}`)}
        </div>,
      )
      return
    }

    const bulletMatch = trimmed.match(/^[-*]\s+(.+)$/)
    if (bulletMatch) {
      if (listOrdered && listItems.length > 0) flushList(idx)
      listOrdered = false
      listItems.push(<li key={`li-${idx}`}>{renderInline(bulletMatch[1], `li-${idx}`)}</li>)
      return
    }

    const numMatch = trimmed.match(/^\d+\.\s+(.+)$/)
    if (numMatch) {
      if (!listOrdered && listItems.length > 0) flushList(idx)
      listOrdered = true
      listItems.push(<li key={`oli-${idx}`}>{renderInline(numMatch[1], `oli-${idx}`)}</li>)
      return
    }

    flushList(idx)
    blocks.push(
      <p key={`p-${idx}`} className="text-xs leading-relaxed text-[var(--ls-ink-secondary)]">
        {renderInline(trimmed, `p-${idx}`)}
      </p>,
    )
  })

  flushList(lines.length)

  return <div className={`space-y-1.5 ${className}`}>{blocks}</div>
}
