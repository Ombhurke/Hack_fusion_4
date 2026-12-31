/**
 * Tool execution list for a department AI run or assistant message.
 * Adapted from OpenMausBot / Ylar (`src/components/ToolActivity.tsx`, Apache-2.0 License).
 */

import { useState } from 'react'
import type { ToolExecutionSummaryItem } from '../types'
import { IconAlert, IconCheck, IconChevronRight } from '../../officer-portal/officerQueueVisuals'

/** predictive.model_health -> Predictive model health. The exact name stays in the details. */
function readableTool(name: string): string {
  const text = name.replace(/[._]/g, ' ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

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
    <ul className="space-y-1" data-testid="tool-activity-list">
      {items.map((item) => {
        const isExpanded = Boolean(expandedIds[item.call_id])
        return (
          <li key={item.call_id} className="min-w-0 text-sm">
            <button
              type="button"
              aria-expanded={isExpanded}
              title={isExpanded ? 'Hide payload' : 'View payload'}
              onClick={() => toggleItem(item.call_id)}
              className="-mx-2 flex w-[calc(100%+1rem)] items-start gap-2.5 rounded-xl px-2 py-2 text-left transition-colors hover:bg-[var(--ls-hover)]"
            >
              {item.allowed ? (
                <IconCheck className="mt-0.5 h-4 w-4 shrink-0 text-[var(--ls-state-success-fg)]" />
              ) : (
                <IconAlert className="mt-0.5 h-4 w-4 shrink-0 text-[var(--ls-state-danger-fg)]" />
              )}
              <span className="min-w-0 flex-1">
                <span className="block font-medium text-[var(--ls-ink)]">{readableTool(item.tool_name)}</span>
                {item.allowed ? null : (
                  <span className="block text-xs font-semibold text-[var(--ls-state-danger-fg)]">{item.policy_outcome}</span>
                )}
                <span className={`mt-0.5 block text-xs leading-relaxed text-[var(--ls-muted)] [overflow-wrap:anywhere] ${isExpanded ? '' : 'line-clamp-2'}`}>
                  {item.summary}
                </span>
              </span>
              <IconChevronRight className={`mt-1 h-3.5 w-3.5 shrink-0 text-[var(--ls-muted)] transition-transform ${isExpanded ? 'rotate-90' : ''}`} />
            </button>
            {isExpanded ? (
              <div className="mb-2 ml-6 space-y-1.5 break-all rounded-xl bg-[var(--ls-surface-subtle)] p-3 font-mono text-[11px] text-[var(--ls-muted)]">
                <p className="text-[var(--ls-ink)]">{item.tool_name}</p>
                <p><span className="font-semibold">Args: </span>{JSON.stringify(item.arguments_preview)}</p>
                <p><span className="font-semibold">Out: </span>{JSON.stringify(item.output_preview)}</p>
              </div>
            ) : null}
          </li>
        )
      })}
    </ul>
  )
}
