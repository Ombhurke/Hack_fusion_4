'use client'
import React, { useEffect, useState } from 'react'
import { StatusBadge } from '../../../components/ui'
import { fetchAgentRegistry, type AgentRegistryResponse } from '../../agent-operations/api'
import { fetchIntegrationStatus, type IntegrationReadinessResponse } from '../agenticApi'
import { ConfigProposalsPanel } from './ConfigProposalsPanel'
import { humanize } from './format'
import type { Overview } from './operationsApi'
import { Age, Empty, Panel, SyncBadge } from './parts'

const READINESS = { operational: 'success', configured_unverified: 'warning', not_configured: 'neutral', unavailable: 'neutral' } as const
const HEALTH = { healthy: 'success', degraded: 'danger', idle: 'neutral', disabled: 'neutral', unknown: 'neutral' } as const

export const SystemsPanel: React.FC<{ overview: Overview | null; version: string }> = ({ overview, version }) => {
  const [registry, setRegistry] = useState<AgentRegistryResponse | null>(null)
  const [readiness, setReadiness] = useState<IntegrationReadinessResponse | null>(null)
  const [loaded, setLoaded] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    void Promise.allSettled([fetchAgentRegistry(controller.signal), fetchIntegrationStatus(controller.signal)]).then(([agents, systems]) => {
      if (controller.signal.aborted) return
      setRegistry(agents.status === 'fulfilled' ? agents.value : null)
      setReadiness(systems.status === 'fulfilled' ? systems.value : null)
      setLoaded(true)
    })
    return () => controller.abort()
  }, [version])

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Panel title="Data sources" note="Age of the newest record from each source.">
        <ul className="space-y-2">{(overview?.sources ?? []).map((s) => (
          <li key={s.source} className="flex items-start justify-between gap-3 text-xs">
            <span><span className="block font-medium text-[var(--ls-ink)]">{humanize(s.source)}</span><span className="text-[var(--ls-muted)]">{s.note} Last record: <Age at={s.last_record_at} missing="none" />.</span></span>
            <SyncBadge status={s.status} />
          </li>
        ))}</ul>
        {overview ? null : <Empty>Source freshness has not loaded.</Empty>}
      </Panel>
      <Panel title="Subsystem readiness" note="Configured but unverified is not the same as working.">
        {readiness?.subsystems.length ? (
          <ul className="space-y-2">{readiness.subsystems.map((s) => (
            <li key={s.subsystem} className="flex items-start justify-between gap-3 text-xs">
              <span><span className="block font-medium text-[var(--ls-ink)]">{humanize(s.subsystem)}</span><span className="text-[var(--ls-muted)]">{s.note}</span></span>
              <StatusBadge size="sm" tone={READINESS[s.status]} label={humanize(s.status)} />
            </li>
          ))}</ul>
        ) : <Empty>{loaded ? 'Readiness could not be loaded.' : 'Loading…'}</Empty>}
      </Panel>
      <Panel title="AI employees" className="lg:col-span-2" note={registry?.data_available ? `${registry.active_count} of ${registry.total_registered} active` : undefined}>
        {registry?.agents.length ? (
          <ul className="grid gap-x-6 gap-y-3 sm:grid-cols-2 xl:grid-cols-3">{registry.agents.map((a) => (
            <li key={a.agent_id} className="flex items-start justify-between gap-3 text-xs">
              <span className="min-w-0">
                <span className="block font-medium text-[var(--ls-ink)]">{a.agent_name}</span>
                <span className="text-[var(--ls-muted)]">{a.completed_executions} of {a.total_executions} runs completed, {a.failed_executions} failed, {a.waiting_approval_executions} waiting</span>
              </span>
              <StatusBadge size="sm" tone={HEALTH[a.health]} label={humanize(a.health)} />
            </li>
          ))}</ul>
        ) : <Empty>{loaded ? registry?.unavailable_reason ?? 'The agent registry could not be loaded.' : 'Loading…'}</Empty>}
      </Panel>
      <ConfigProposalsPanel />
    </div>
  )
}
