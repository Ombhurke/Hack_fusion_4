import React, { useCallback, useEffect, useState } from 'react'
import { featureAuthFetch } from '../sharedAuthFetch'
import { extractApiErrorDetail } from '../../utils/apiError'

export interface SupportCounts {
  total_supporters: number
  photo_verified_count: number
  nearby_count: number
  unverified_count: number
  weighted_score: number
  suspicious_surge_flag: boolean
}

export interface NearbyGrievanceItem {
  grievance_id: string
  tracking_ref: string
  title: string
  public_summary: string
  category_name: string | null
  department_name: string | null
  broad_locality: string | null
  broad_taluka: string | null
  distance_band: string
  distance_meters: number | null
  status: string
  priority: string | null
  created_at: string
  supports: SupportCounts
  has_supported: boolean
  is_own_report: boolean
  recommended_target_hours: number | null
}

interface NearbyResponse {
  radius_meters: number
  location_basis: 'gps' | 'locality' | 'none'
  items: NearbyGrievanceItem[]
  total: number
  privacy_note: string
}

interface NearbyGrievancesSectionProps {
  defaultLocality?: string | null
  defaultTaluka?: string | null
}

export const NearbyGrievancesSection: React.FC<NearbyGrievancesSectionProps> = ({
  defaultLocality,
  defaultTaluka,
}) => {
  const [coords, setCoords] = useState<{ lat: number; lon: number } | null>(null)
  const [locality, setLocality] = useState(defaultLocality ?? '')
  const [taluka, setTaluka] = useState(defaultTaluka ?? '')
  const [radius, setRadius] = useState<number>(2500)
  const [items, setItems] = useState<NearbyGrievanceItem[]>([])
  const [privacyNote, setPrivacyNote] = useState('')
  const [loading, setLoading] = useState(false)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [feedback, setFeedback] = useState<string | null>(null)

  const loadNearby = useCallback(async () => {
    const qs = new URLSearchParams({ radius_meters: String(radius) })
    if (coords) {
      qs.set('latitude', String(coords.lat))
      qs.set('longitude', String(coords.lon))
    }
    if (locality.trim()) qs.set('locality', locality.trim())
    if (taluka.trim()) qs.set('taluka', taluka.trim())
    if (!coords && !locality.trim() && !taluka.trim()) {
      setItems([])
      return
    }
    setLoading(true)
    setError(null)
    try {
      const res = await featureAuthFetch(`/citizen/nearby-grievances?${qs.toString()}`)
      if (!res.ok) {
        const body = await res.json().catch(() => null)
        throw new Error(extractApiErrorDetail(body, `Unable to load nearby issues (${res.status})`))
      }
      const data = (await res.json()) as NearbyResponse
      setItems(data.items)
      setPrivacyNote(data.privacy_note)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load nearby grievances.')
    } finally {
      setLoading(false)
    }
  }, [coords, locality, taluka, radius])

  useEffect(() => {
    queueMicrotask(() => {
      void loadNearby()
    })
  }, [loadNearby])

  const handleUseGps = () => {
    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      setError('Location services are unavailable in this browser. Enter your locality below.')
      return
    }
    setError(null)
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setCoords({ lat: pos.coords.latitude, lon: pos.coords.longitude })
        setFeedback('Live location updated — showing issues within your selected radius.')
      },
      () => setError('Location permission denied. Enter your locality or taluka instead.'),
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 },
    )
  }

  const handleToggleSupport = async (item: NearbyGrievanceItem) => {
    setBusyId(item.grievance_id)
    setError(null)
    setFeedback(null)
    try {
      if (item.has_supported) {
        const res = await featureAuthFetch(
          `/citizen/grievances/${encodeURIComponent(item.tracking_ref)}/support`,
          { method: 'DELETE' },
        )
        if (!res.ok) {
          const body = await res.json().catch(() => null)
          throw new Error(extractApiErrorDetail(body, 'Unable to withdraw support.'))
        }
        setFeedback(`Withdrew support for ${item.tracking_ref}.`)
      } else {
        const res = await featureAuthFetch(
          `/citizen/grievances/${encodeURIComponent(item.tracking_ref)}/support`,
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              latitude: coords?.lat ?? null,
              longitude: coords?.lon ?? null,
              locality: locality.trim() || null,
              taluka: taluka.trim() || null,
            }),
          },
        )
        if (!res.ok) {
          const body = await res.json().catch(() => null)
          throw new Error(extractApiErrorDetail(body, 'Unable to record support.'))
        }
        const payload = (await res.json()) as { message: string }
        setFeedback(payload.message)
      }
      await loadNearby()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Support update failed.')
    } finally {
      setBusyId(null)
    }
  }

  return (
    <section className="space-y-4 rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 shadow-xs">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-[var(--ls-ink)]">
            Nearby Civic Issues
          </h2>
          <p className="text-xs text-[var(--ls-muted)]">
            Only non-sensitive issues near your location appear here. Confirming an issue helps officers prioritise faster resolution.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Nearby search radius"
            value={radius}
            onChange={(e) => setRadius(Number(e.target.value))}
            className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-2.5 py-1.5 text-xs font-medium text-[var(--ls-ink)]"
          >
            <option value={1000}>Within 1 km</option>
            <option value={2500}>Within 2.5 km</option>
            <option value={5000}>Within 5 km</option>
          </select>
          <button
            type="button"
            onClick={handleUseGps}
            className="rounded-lg bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-semibold text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
          >
            {coords ? 'Update Live GPS' : 'Use Live Location'}
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <input
          type="text"
          value={locality}
          onChange={(e) => setLocality(e.target.value)}
          placeholder="Locality / area (e.g. Nanded)"
          className="min-w-[180px] flex-1 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-3 py-1.5 text-xs text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)]"
        />
        <input
          type="text"
          value={taluka}
          onChange={(e) => setTaluka(e.target.value)}
          placeholder="Taluka (optional)"
          className="min-w-[150px] rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-3 py-1.5 text-xs text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)]"
        />
        <button
          type="button"
          onClick={() => void loadNearby()}
          className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-3 py-1.5 text-xs font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
        >
          Search Nearby
        </button>
      </div>

      {error ? (
        <p role="alert" className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-3 py-2 text-xs text-[var(--ls-state-danger-fg)]">
          {error}
        </p>
      ) : null}
      {feedback ? (
        <p role="status" className="rounded-lg border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-3 py-2 text-xs text-[var(--ls-state-success-fg)]">
          {feedback}
        </p>
      ) : null}

      {loading ? (
        <p className="text-xs text-[var(--ls-muted)]">Finding nearby grievances…</p>
      ) : !coords && !locality.trim() && !taluka.trim() ? (
        <p className="rounded-xl border border-dashed border-[var(--ls-divider)] p-4 text-center text-xs text-[var(--ls-muted)]">
          Tap <strong>Use Live Location</strong> or enter your locality above to view nearby civic issues.
        </p>
      ) : items.length === 0 ? (
        <p className="rounded-xl border border-dashed border-[var(--ls-divider)] p-4 text-center text-xs text-[var(--ls-muted)]">
          No active non-sensitive grievances found near your selected area.
        </p>
      ) : (
        <ul className="max-h-[380px] space-y-2.5 overflow-y-auto pr-1">
          {items.map((item) => (
            <li
              key={item.grievance_id}
              className="flex flex-col justify-between gap-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3.5 sm:flex-row sm:items-center"
            >
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-center gap-2 text-[11px]">
                  <span className="font-mono font-semibold text-[var(--ls-brand)]">
                    {item.tracking_ref}
                  </span>
                  <span className="rounded-full bg-[var(--ls-surface-subtle)] px-2 py-0.5 font-medium text-[var(--ls-ink-secondary)]">
                    {item.distance_band}
                  </span>
                  {item.category_name ? (
                    <span className="text-[var(--ls-muted)]">{item.category_name}</span>
                  ) : null}
                  {item.supports.suspicious_surge_flag ? (
                    <span className="rounded-full bg-[var(--ls-state-warning-bg)] px-2 py-0.5 font-semibold text-[var(--ls-state-warning-fg)]">
                      Under review
                    </span>
                  ) : null}
                </div>
                <p className="truncate text-sm font-semibold text-[var(--ls-ink)]">
                  {item.title}
                </p>
                <div className="flex flex-wrap items-center gap-3 text-[11px] text-[var(--ls-muted)]">
                  <span>Status: <strong className="text-[var(--ls-ink-secondary)]">{item.status}</strong></span>
                  <span>
                    {item.supports.total_supporters} affected
                    {item.supports.photo_verified_count > 0
                      ? ` · ${item.supports.photo_verified_count} photo-verified`
                      : ''}
                  </span>
                  {item.broad_locality ? <span>{item.broad_locality}</span> : null}
                </div>
              </div>

              <div className="shrink-0">
                {item.is_own_report ? (
                  <span className="inline-flex rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-1.5 text-[11px] font-semibold text-[var(--ls-muted)]">
                    Your report
                  </span>
                ) : (
                  <button
                    type="button"
                    disabled={busyId === item.grievance_id}
                    onClick={() => void handleToggleSupport(item)}
                    className={`rounded-full px-3.5 py-1.5 text-xs font-semibold transition disabled:opacity-60 ${
                      item.has_supported
                        ? 'border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)] hover:bg-[var(--ls-state-success-bg)]'
                        : 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]'
                    }`}
                  >
                    {busyId === item.grievance_id
                      ? 'Saving…'
                      : item.has_supported
                        ? 'Affected ✓'
                        : "I'm affected too"}
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}

      {privacyNote ? (
        <p className="text-[11px] text-[var(--ls-muted)]">{privacyNote}</p>
      ) : null}
    </section>
  )
}
