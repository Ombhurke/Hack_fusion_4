/*
 * Adapted from OpenMausBot / Ylar (src/components/bot-settings/ToolSelectionCard.tsx)
 * Copyright 2026 Milind Soni and OpenMausBot contributors — Apache License 2.0.
 */

import type { PermissionMode, ToolCatalogItem, ToolGrantInput } from '../types'

interface ToolSelectionCardProps {
  tools: ToolCatalogItem[]
  grants: ToolGrantInput[]
  approvalTools: string[]
  onChange: (nextGrants: ToolGrantInput[]) => void
}

const MODES: Array<{ value: PermissionMode; label: string }> = [
  { value: 'allow', label: 'Allow' },
  { value: 'require_approval', label: 'Require Approval' },
  { value: 'deny', label: 'Deny' },
]

export function ToolSelectionCard({
  tools,
  grants,
  approvalTools,
  onChange,
}: ToolSelectionCardProps) {
  const grantMap = new Map(grants.map((g) => [g.tool_name, g]))
  const approvalSet = new Set(approvalTools)

  const handleModeChange = (tool: ToolCatalogItem, nextMode: PermissionMode) => {
    const existing = grantMap.get(tool.tool_name)
    const nextList = grants.filter((g) => g.tool_name !== tool.tool_name)
    nextList.push({
      tool_name: tool.tool_name,
      permission_mode: nextMode,
      scope_patterns: existing?.scope_patterns ?? [],
      constraints: existing?.constraints ?? {},
    })
    nextList.sort((a, b) => a.tool_name.localeCompare(b.tool_name))
    onChange(nextList)
  }

  const handleRemoveGrant = (toolName: string) => {
    onChange(grants.filter((g) => g.tool_name !== toolName))
  }

  const handleScopeChange = (tool: ToolCatalogItem, rawValue: string) => {
    const existing = grantMap.get(tool.tool_name) ?? {
      tool_name: tool.tool_name,
      permission_mode: tool.requires_human_approval ? ('require_approval' as const) : ('allow' as const),
      scope_patterns: [],
      constraints: {},
    }
    const patterns = rawValue
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)
    const nextList = grants.filter((g) => g.tool_name !== tool.tool_name)
    nextList.push({
      ...existing,
      scope_patterns: patterns,
    })
    nextList.sort((a, b) => a.tool_name.localeCompare(b.tool_name))
    onChange(nextList)
  }

  return (
    <div className="space-y-2.5">
      {tools.map((tool) => {
        const current = grantMap.get(tool.tool_name)
        const activeMode = current?.permission_mode ?? 'deny'
        const isHighRiskUnapproved =
          activeMode === 'allow' &&
          tool.requires_human_approval &&
          !approvalSet.has(tool.tool_name)

        return (
          <div
            key={tool.tool_name}
            className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-3"
          >
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium text-[var(--ls-ink)]">
                    {tool.display_name}
                  </span>
                  <code className="rounded bg-[#f1f5f9] px-1.5 py-0.5 font-mono text-[11px] text-[#334155]">
                    {tool.tool_name}
                  </code>
                  <span
                    className={`rounded border px-1.5 py-0.5 text-[11px] font-medium ${
                      tool.risk_tier === 'high'
                        ? 'border-amber-300 bg-amber-50 text-amber-800'
                        : tool.risk_tier === 'medium'
                          ? 'border-slate-300 bg-slate-50 text-slate-700'
                          : 'border-emerald-200 bg-emerald-50 text-emerald-800'
                    }`}
                  >
                    {tool.risk_tier} risk
                  </span>
                  {!current ? (
                    <span className="text-[11px] text-[var(--ls-muted)]">Not granted</span>
                  ) : null}
                </div>
                <p className="mt-1 text-xs text-[var(--ls-muted)]">{tool.description}</p>
              </div>

              <div className="flex items-center gap-1" role="group" aria-label={`Permission for ${tool.tool_name}`}>
                {MODES.map((m) => {
                  const selected = current?.permission_mode === m.value
                  return (
                    <button
                      key={m.value}
                      type="button"
                      onClick={() => handleModeChange(tool, m.value)}
                      className={`rounded border px-2.5 py-1 text-xs font-medium transition-colors ${
                        selected
                          ? m.value === 'deny'
                            ? 'border-rose-700 bg-rose-700 text-white'
                            : m.value === 'require_approval'
                              ? 'border-[#14213d] bg-[#14213d] text-white'
                              : 'border-[#8b1e24] bg-[#8b1e24] text-white'
                          : 'border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-slate-50'
                      }`}
                    >
                      {m.label}
                    </button>
                  )
                })}
                {current ? (
                  <button
                    type="button"
                    onClick={() => handleRemoveGrant(tool.tool_name)}
                    className="ml-1 rounded border border-[var(--ls-border)] px-2 py-1 text-xs text-[var(--ls-muted)] hover:bg-slate-100"
                    title="Clear grant"
                  >
                    Clear
                  </button>
                ) : null}
              </div>
            </div>

            {current && tool.supports_scope_patterns ? (
              <div className="mt-2.5 flex flex-wrap items-center gap-2">
                <label
                  htmlFor={`scope-${tool.tool_name}`}
                  className="text-[11px] font-medium text-[var(--ls-muted)]"
                >
                  Scope patterns (comma-separated):
                </label>
                <input
                  id={`scope-${tool.tool_name}`}
                  type="text"
                  value={current.scope_patterns.join(', ')}
                  onChange={(e) => handleScopeChange(tool, e.target.value)}
                  placeholder="e.g. ward:12, category:WATER_LEAK"
                  className="min-w-[220px] flex-1 rounded border border-[var(--ls-border)] bg-white px-2.5 py-1 font-mono text-xs text-[var(--ls-ink)]"
                />
              </div>
            ) : null}

            {isHighRiskUnapproved ? (
              <p className="mt-2 text-xs font-medium text-rose-700">
                High-risk tool requires &ldquo;Require Approval&rdquo; or inclusion in Human Approval policy before saving.
              </p>
            ) : null}
          </div>
        )
      })}
    </div>
  )
}
