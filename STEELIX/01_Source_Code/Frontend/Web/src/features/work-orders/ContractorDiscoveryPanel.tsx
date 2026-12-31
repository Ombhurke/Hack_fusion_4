import React, { useMemo, useState } from 'react'
import { Circle, CircleMarker, MapContainer, Popup, TileLayer } from 'react-leaflet'
import { StatusBadge } from '../../components/ui'
import { ACTIVE_TILE_PROVIDER } from '../location/map-config'
import {
  discoverContractors,
  type ContractorDiscoveryCandidate,
  type ContractorDiscoveryResponse,
  type EligibleGrievanceForWorkOrder,
  type WorkOrderItem,
} from './workOrdersApi'

interface ContractorDiscoveryPanelProps {
  eligibleGrievances: EligibleGrievanceForWorkOrder[]
  workOrders: WorkOrderItem[]
  onSelectForAssignment: (
    candidate: ContractorDiscoveryCandidate,
    grievanceRef: string,
  ) => void
}

export const ContractorDiscoveryPanel: React.FC<ContractorDiscoveryPanelProps> = ({
  eligibleGrievances,
  workOrders,
  onSelectForAssignment,
}) => {
  const grievanceChoices = useMemo(() => {
    const seen = new Set<string>()
    const out: Array<{ ref: string; title: string; department_id: string }> = []
    for (const g of eligibleGrievances) {
      if (!seen.has(g.tracking_ref)) {
        seen.add(g.tracking_ref)
        out.push({ ref: g.tracking_ref, title: g.title, department_id: g.department_id })
      }
    }
    for (const w of workOrders) {
      if (!seen.has(w.tracking_ref)) {
        seen.add(w.tracking_ref)
        out.push({ ref: w.tracking_ref, title: w.title, department_id: w.department_id })
      }
    }
    return out
  }, [eligibleGrievances, workOrders])

  const [grievanceRef, setGrievanceRef] = useState(grievanceChoices[0]?.ref ?? '')
  const [skillsInput, setSkillsInput] = useState('')
  const [maxDistInput, setMaxDistInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<ContractorDiscoveryResponse | null>(null)

  const runDiscovery = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!grievanceRef.trim()) return
    setLoading(true)
    setError(null)
    try {
      const skills = skillsInput
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean)
      const maxDist = maxDistInput.trim() ? Number(maxDistInput.trim()) : undefined
      const data = await discoverContractors({
        grievanceRefOrId: grievanceRef.trim(),
        requiredSkills: skills.length > 0 ? skills : undefined,
        maxDistanceKm: maxDist && !Number.isNaN(maxDist) ? maxDist : undefined,
      })
      setResult(data)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to discover contractors.')
    } finally {
      setLoading(false)
    }
  }

  const mappableCandidates = useMemo(() => {
    if (!result) return []
    return result.candidates.filter(
      (c) => c.contractor.base_latitude != null && c.contractor.base_longitude != null,
    )
  }, [result])

  return (
    <div className="space-y-4">
      <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 shadow-xs">
        <div className="mb-3">
          <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
            Deterministic Eligibility &amp; Nearest Contractor Discovery
          </h2>
          <p className="text-xs text-[var(--ls-muted)]">
            Evaluates verified active status, department scope, required skills/service category,
            service-area coverage, real coordinate distance, availability, and live workload.
            Discovery never creates an automatic assignment.
          </p>
        </div>

        <form onSubmit={(e) => void runDiscovery(e)} className="grid grid-cols-1 gap-3 md:grid-cols-4">
          <div>
            <label htmlFor="disc-grievance" className="mb-1 block text-xs font-medium text-[var(--ls-ink)]">
              Grievance Reference *
            </label>
            {grievanceChoices.length > 0 ? (
              <select
                id="disc-grievance"
                value={grievanceRef}
                onChange={(e) => setGrievanceRef(e.target.value)}
                required
                className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
              >
                <option value="">-- Select Grievance --</option>
                {grievanceChoices.map((g) => (
                  <option key={g.ref} value={g.ref}>
                    {g.ref} — {g.title}
                  </option>
                ))}
              </select>
            ) : (
              <input
                id="disc-grievance"
                type="text"
                value={grievanceRef}
                onChange={(e) => setGrievanceRef(e.target.value)}
                placeholder="e.g. LS-2026-..."
                required
                className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
              />
            )}
          </div>
          <div>
            <label htmlFor="disc-skills" className="mb-1 block text-xs font-medium text-[var(--ls-ink)]">
              Required Skills Override
            </label>
            <input
              id="disc-skills"
              type="text"
              value={skillsInput}
              onChange={(e) => setSkillsInput(e.target.value)}
              placeholder="e.g. valve repair, desilting"
              className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
            />
          </div>
          <div>
            <label htmlFor="disc-maxdist" className="mb-1 block text-xs font-medium text-[var(--ls-ink)]">
              Max Distance Filter (km)
            </label>
            <input
              id="disc-maxdist"
              type="number"
              min={1}
              max={500}
              step="0.5"
              value={maxDistInput}
              onChange={(e) => setMaxDistInput(e.target.value)}
              placeholder="Optional radius limit"
              className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
            />
          </div>
          <div className="flex items-end">
            <button
              type="submit"
              disabled={loading || !grievanceRef.trim()}
              className="w-full rounded bg-[var(--ls-brand)] px-3.5 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
            >
              {loading ? 'Evaluating...' : 'Run Discovery'}
            </button>
          </div>
        </form>
      </section>

      {error ? (
        <div role="alert" className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3 text-xs text-[var(--ls-state-danger-fg)]">
          {error}
        </div>
      ) : null}

      {result ? (
        <div className="space-y-4">
          <div className="rounded-lg border border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)]/50 p-3.5 text-xs text-[var(--ls-ink)]">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <span className="font-semibold text-[var(--ls-heading)]">
                  {result.tracking_ref} · {result.department_name}
                </span>
                <span className="ml-2 text-[var(--ls-ink-secondary)]">{result.location_label}</span>
              </div>
              <div className="flex flex-wrap gap-2">
                <StatusBadge
                  label={`${result.eligible_count}/${result.total_evaluated} Eligible`}
                  tone={result.eligible_count > 0 ? 'success' : 'danger'}
                />
                {result.discovery_log_id ? (
                  <span className="font-mono text-[11px] text-[var(--ls-muted)]">
                    Audit Log: {result.discovery_log_id.slice(0, 8)}
                  </span>
                ) : null}
              </div>
            </div>
            <p className="mt-1 text-[11px] text-[var(--ls-ink-secondary)]">{result.advisory_notice}</p>
          </div>

          {/* Map ONLY when verified grievance coordinates exist */}
          {result.location_available &&
          result.grievance_latitude != null &&
          result.grievance_longitude != null ? (
            <section
              aria-label="Discovery Geographic Map"
              className="overflow-hidden rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] shadow-xs"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-divider)] px-4 py-2.5 text-xs">
                <span className="font-semibold text-[var(--ls-heading)]">
                  Verified Grievance Coordinates ({result.grievance_latitude.toFixed(4)},{' '}
                  {result.grievance_longitude.toFixed(4)})
                </span>
                <span className="text-[11px] text-[var(--ls-ink-secondary)]">
                  Source: {result.location_source ?? 'verified'} · Mappable Contractors:{' '}
                  {mappableCandidates.length}/{result.total_evaluated}
                </span>
              </div>
              <div className="h-72 w-full">
                <MapContainer
                  center={[result.grievance_latitude, result.grievance_longitude]}
                  zoom={12}
                  style={{ height: '100%', width: '100%' }}
                >
                  <TileLayer url={ACTIVE_TILE_PROVIDER.url} attribution={ACTIVE_TILE_PROVIDER.attribution} />
                  <CircleMarker
                    center={[result.grievance_latitude, result.grievance_longitude]}
                    radius={9}
                    pathOptions={{ color: '#b91c1c', fillColor: '#dc2626', fillOpacity: 0.9 }}
                  >
                    <Popup>
                      <strong>Grievance {result.tracking_ref}</strong>
                      <br />
                      {result.location_label}
                    </Popup>
                  </CircleMarker>

                  {mappableCandidates.map((cand) => {
                    const lat = cand.contractor.base_latitude as number
                    const lon = cand.contractor.base_longitude as number
                    const color = cand.eligible ? '#047857' : '#64748b'
                    return (
                      <React.Fragment key={cand.contractor.id}>
                        <CircleMarker
                          center={[lat, lon]}
                          radius={7}
                          pathOptions={{ color, fillColor: color, fillOpacity: 0.85 }}
                        >
                          <Popup>
                            <strong>{cand.contractor.full_name}</strong> ({cand.eligibility_result})
                            <br />
                            {cand.distance_km !== null ? `${cand.distance_km.toFixed(2)} km away` : 'Distance N/A'}
                          </Popup>
                        </CircleMarker>
                        {cand.contractor.service_radius_km ? (
                          <Circle
                            center={[lat, lon]}
                            radius={cand.contractor.service_radius_km * 1000}
                            pathOptions={{ color, fillOpacity: 0.05, weight: 1 }}
                          />
                        ) : null}
                      </React.Fragment>
                    )
                  })}
                </MapContainer>
              </div>
            </section>
          ) : (
            <div className="rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-3.5 text-xs text-[var(--ls-state-warning-fg)]">
              <strong>Map Unavailable:</strong>{' '}
              {result.location_unavailable_reason ??
                'Verified grievance coordinates are not recorded; no synthetic map pin was generated.'}
            </div>
          )}

          {result.eligible_count === 0 ? (
            <div className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-4 text-xs text-[var(--ls-state-danger-fg)]">
              No eligible contractors satisfied all deterministic policy constraints (verification,
              skills, service area, availability, and capacity). Review blocking reasons below.
            </div>
          ) : null}

          <div className="space-y-3">
            {result.candidates.map((cand) => {
              const isRecommended = result.recommended_contractor_id === cand.contractor.id
              return (
                <article
                  key={cand.contractor.id}
                  className={`rounded-lg border bg-[var(--ls-surface)] p-4 shadow-xs space-y-2.5 ${
                    cand.eligible ? 'border-[var(--ls-state-success-border)]' : 'border-[var(--ls-border)]'
                  }`}
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="text-sm font-semibold text-[var(--ls-heading)]">
                          {cand.contractor.full_name}
                        </h3>
                        {cand.contractor.organization_name ? (
                          <span className="text-xs text-[var(--ls-ink-secondary)]">
                            ({cand.contractor.organization_name})
                          </span>
                        ) : null}
                        <StatusBadge
                          label={cand.eligibility_result}
                          tone={cand.eligible ? 'success' : 'danger'}
                        />
                        {isRecommended ? (
                          <StatusBadge label="Advisory Top Match" tone="info" />
                        ) : null}
                      </div>
                      <p className="mt-0.5 text-xs text-[var(--ls-ink-secondary)]">
                        Score: <span className="font-mono font-semibold">{cand.suitability_score}/100</span>{' '}
                        · Distance:{' '}
                        <span className="font-mono">
                          {cand.distance_km !== null ? `${cand.distance_km.toFixed(2)} km` : 'Unavailable'}
                        </span>{' '}
                        · Skill: <span>{cand.skill_match}</span> · Area:{' '}
                        <span>{cand.service_area_match}</span> · Workload:{' '}
                        <span>{cand.workload_summary}</span>
                      </p>
                    </div>

                    {cand.eligible ? (
                      <button
                        type="button"
                        onClick={() => onSelectForAssignment(cand, result.tracking_ref)}
                        className="rounded bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
                      >
                        Select for Assignment
                      </button>
                    ) : null}
                  </div>

                  <div className="grid grid-cols-1 gap-1.5 md:grid-cols-2 text-[11px]">
                    {cand.factors.map((f) => (
                      <div key={f.factor} className="rounded bg-[var(--ls-surface-subtle)] px-2.5 py-1.5">
                        <span className="font-semibold text-[var(--ls-ink)]">{f.factor}:</span>{' '}
                        <span
                          className={
                            f.status === 'MATCHED'
                              ? 'text-[var(--ls-state-success-fg)] font-medium'
                              : f.status === 'MISMATCH' || f.status === 'BLOCKED'
                                ? 'text-[var(--ls-state-danger-fg)] font-medium'
                                : 'text-[var(--ls-state-warning-fg)] font-medium'
                          }
                        >
                          [{f.status}]
                        </span>{' '}
                        <span className="text-[var(--ls-ink-secondary)]">{f.detail}</span>
                      </div>
                    ))}
                  </div>

                  {cand.blocking_reasons.length > 0 ? (
                    <p className="text-xs text-[var(--ls-state-danger-fg)]">
                      Ineligible: {cand.blocking_reasons.join('; ')}
                    </p>
                  ) : null}

                  {cand.unavailable_fields.length > 0 ? (
                    <p className="text-[11px] text-[var(--ls-state-warning-fg)]">
                      Unavailable data: {cand.unavailable_fields.join(', ')}
                    </p>
                  ) : null}
                </article>
              )
            })}
          </div>
        </div>
      ) : null}
    </div>
  )
}
