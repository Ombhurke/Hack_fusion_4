/**
 * Tool execution list for a department AI run or assistant message.
 * Adapted from OpenMausBot / Ylar (`src/components/ToolActivity.tsx`, Apache-2.0 License).
 */

import { useState } from 'react'
import type { ToolExecutionSummaryItem } from '../types'

interface ToolActivityListProps {
  items: ToolExecutionSummaryItem[]
}

export function ToolActivityList({ items }: ToolActivityListProps) {
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({})

  if (items.length === 0) {
    return null
  }

  const toggleItem = (callId: string) => {
    setExpandedIds((prev) => ({ ...prev, [callId]: !prev[callId] }))
  }

  return (
    <div className="space-y-1.5" data-testid="tool-activity-list">
      {items.map((item) => {
        const isExpanded = Boolean(expandedIds[item.call_id])
        return (
          <div
            key={item.call_id}
            className="min-w-0 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-2.5 text-xs"
          >
            <div className="flex min-w-0 items-center justify-between gap-2">
              <span
                title={item.tool_name}
                className="min-w-0 flex-1 truncate font-mono text-[11px] font-semibold text-[var(--ls-heading)]"
              >
                {item.tool_name}
              </span>
              <span
                className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                  item.allowed
                    ? 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
                    : 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
                }`}
              >
                {item.allowed ? 'Done' : item.policy_outcome}
              </span>
            </div>
            <p className="mt-1 line-clamp-2 text-[11.5px] leading-snug text-[var(--ls-ink-secondary)]">
              {item.summary}
            </p>
            <button
              type="button"
              onClick={() => toggleItem(item.call_id)}
              className="mt-1 text-[10.5px] font-medium text-[var(--ls-muted)] underline-offset-2 hover:text-[var(--ls-ink)] hover:underline"
            >
              {isExpanded ? 'Hide payload' : 'View payload'}
            </button>
            {isExpanded ? (
              <div className="mt-1.5 space-y-1 overflow-x-auto border-t border-[var(--ls-divider)] pt-1.5 font-mono text-[10.5px] text-[var(--ls-muted)]">
                <div className="break-all">
                  <span className="font-semibold text-[var(--ls-ink)]">Args: </span>
                  {JSON.stringify(item.arguments_preview)}
                </div>
                <div className="break-all">
                  <span className="font-semibold text-[var(--ls-ink)]">Out: </span>
                  {JSON.stringify(item.output_preview)}
                </div>
              </div>
            ) : null}
          </div>
        )
      })}
    </div>
  )
}
