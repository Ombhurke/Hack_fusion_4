import React, { useEffect, useState } from 'react'
import { fetchAgentRegistry, type AgentRegistryResponse } from '../api'

const HEALTH_BADGE: Record<string, string> = {
  healthy: 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]',
  idle: 'border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)]',
  degraded: 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]',
  disabled: 'border-[var(--ls-border-strong)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)]',
  unknown: 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-muted)]',
}

const CAP_BADGE: Record<string, { label: string; cls: string }> = {
  operational: { label: 'Operational', cls: 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]' },
  unavailable_missing_config: {
    label: 'Missing Config',
    cls: 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]',
  },
  planned: { label: 'Planned', cls: 'border-[var(--ls-border-strong)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)]' },
}

export const AgentRegistryPanel: React.FC = () => {
  const [data, setData] = useState<AgentRegistryResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    void fetchAgentRegistry(controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) {
          setData(res)
          setError(null)
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setError(err instanceof Error ? err.message : 'Unable to load agent registry.')
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [])

  if (loading) {
    return (
      <div
        role="status"
        className="rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6 text-xs text-[var(--ls-muted)]"
      >
        Loading registered agents, capabilities, and health telemetry...
      </div>
    )
  }

  if (error || !data) {
    return (
      <div
        role="alert"
        className="rounded-xl border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-4 text-xs text-[var(--ls-state-danger-fg)]"
      >
        {error || 'Agent registry data is unavailable.'}
      </div>
    )
  }

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[
          { label: 'Registered Agents', value: data.total_registered, tone: 'text-[var(--ls-ink)]' },
          { label: 'Active', value: data.active_count, tone: 'text-[var(--ls-state-success-fg)]' },
          { label: 'Disabled', value: data.disabled_count, tone: 'text-[var(--ls-ink-secondary)]' },
          { label: 'Degraded Health', value: data.degraded_count, tone: 'text-[var(--ls-state-warning-fg)]' },
        ].map((stat) => (
          <div
            key={stat.label}
            className="rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 shadow-2xs"
          >
            <p className="text-[11px] font-medium text-[var(--ls-muted)]">{stat.label}</p>
            <p className={`ls-tabular mt-1 text-2xl font-bold ${stat.tone}`}>{stat.value}</p>
          </div>
        ))}
      </div>

      {!data.data_available && data.unavailable_reason ? (
        <p className="rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3.5 py-2.5 text-xs text-[var(--ls-state-warning-fg)]">
          {data.unavailable_reason}
        </p>
      ) : null}

      <section className="space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 shadow-xs">
        <div className="border-b border-[var(--ls-divider)] pb-2.5">
          <h2 className="text-sm font-semibold text-[var(--ls-ink)]">Registered Agents</h2>
          <p className="text-[11px] text-[var(--ls-muted)]">
            Backed by app.department_agents, app.agent_tool_grants, and app.department_ai_runs.
          </p>
        </div>

        {data.agents.length === 0 ? (
          <p className="py-4 text-xs text-[var(--ls-muted)]">
            No registered department agents found in this database.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[680px] border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-[var(--ls-divider)] text-[11px] uppercase text-[var(--ls-muted)]">
                  <th className="py-2 pr-3">Agent</th>
                  <th className="py-2 pr-3">Department</th>
                  <th className="py-2 pr-3">Health</th>
                  <th className="py-2 pr-3">Permissions</th>
                  <th className="py-2 pr-3">Runs (Done / Fail)</th>
                  <th className="py-2">Last Activity</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--ls-divider)]">
                {data.agents.map((ag) => (
                  <tr key={ag.agent_id} className="align-top">
                    <td className="py-3 pr-3">
                      <p className="font-semibold text-[var(--ls-ink)]">{ag.agent_name}</p>
                      <p className="mt-0.5 font-mono text-[10px] text-[var(--ls-muted)]">
                        {ag.agent_id}
                      </p>
                    </td>
                    <td className="py-3 pr-3 text-[var(--ls-ink-secondary)]">
                      {ag.department_name || ag.department_code || '—'}
                    </td>
                    <td className="py-3 pr-3">
                      <span
                        className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] font-semibold capitalize ${
                          HEALTH_BADGE[ag.health] ?? HEALTH_BADGE.unknown
                        }`}
                      >
                        {ag.health}
                      </span>
                    </td>
                    <td className="py-3 pr-3 text-[var(--ls-ink-secondary)]">
                      {ag.permissions.length} grant{ag.permissions.length === 1 ? '' : 's'}
                    </td>
                    <td className="py-3 pr-3 font-mono text-[11px] text-[var(--ls-ink)]">
                      {ag.completed_executions} / {ag.failed_executions}
                    </td>
                    <td className="py-3 text-[11px] text-[var(--ls-muted)]">
                      {ag.last_execution_at
                        ? new Date(ag.last_execution_at).toLocaleString()
                        : 'No runs yet'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 shadow-xs">
        <div className="border-b border-[var(--ls-divider)] pb-2.5">
          <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
            Intelligence Capability Matrix
          </h2>
          <p className="text-[11px] text-[var(--ls-muted)]">
            Honest status of each capability based on live server configuration.
          </p>
        </div>
        <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
          {data.capabilities.map((cap) => {
            const badge = CAP_BADGE[cap.status] ?? CAP_BADGE.planned
            return (
              <div
                key={cap.capability_id}
                className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3 text-xs"
              >
                <div className="flex items-start justify-between gap-2">
                  <p className="font-semibold text-[var(--ls-ink)]">{cap.name}</p>
                  <span
                    className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${badge.cls}`}
                  >
                    {badge.label}
                  </span>
                </div>
                <p className="mt-1 font-mono text-[10px] text-[var(--ls-muted)]">
                  {cap.module_ref}
                </p>
                <p className="mt-1 text-[11px] text-[var(--ls-ink-secondary)]">{cap.note}</p>
              </div>
            )
          })}
        </div>
      </section>

      <section className="space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 shadow-xs">
        <div className="border-b border-[var(--ls-divider)] pb-2.5">
          <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
            Group 3 ↔ Group 4 Event Contracts
          </h2>
          <p className="text-[11px] text-[var(--ls-muted)]">
            Shared correlation-ID event schemas for orchestration (n8n) and work-order integration.
          </p>
        </div>
        <ul className="space-y-2 text-xs">
          {data.event_contracts.map((ev) => (
            <li
              key={ev.event_name}
              className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono text-xs font-semibold text-[var(--ls-brand)]">
                  {ev.event_name}
                </span>
                <span className="text-[10px] text-[var(--ls-muted)]">Producer: {ev.producer}</span>
              </div>
              <p className="mt-1 text-[11px] text-[var(--ls-ink-secondary)]">{ev.description}</p>
              <p className="mt-1 font-mono text-[10px] text-[var(--ls-muted)]">
                Keys: {ev.correlation_fields.join(', ')}
              </p>
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}
