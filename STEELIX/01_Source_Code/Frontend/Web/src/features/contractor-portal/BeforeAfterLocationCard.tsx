import React from 'react'
import { StatusBadge, type BadgeTone } from '../../components/ui'
import type { BeforeAfterLocationComparison } from './contractorApi'

export interface BeforeAfterLocationCardProps {
  comparison: BeforeAfterLocationComparison
  siteLatitude?: number | null
  siteLongitude?: number | null
  googleMapsUrl?: string | null
  className?: string
}

function formatCoord(lat: number | null | undefined, lon: number | null | undefined): string {
  if (typeof lat !== 'number' || typeof lon !== 'number') return 'Not available'
  return `${lat.toFixed(6)}, ${lon.toFixed(6)}`
}

function formatSourceLabel(source: string | null | undefined): string {
  if (source === 'exif') return 'Photo EXIF'
  if (source === 'device_reported') return 'Device GPS'
  return 'Unavailable'
}

function comparisonBadge(comparison: BeforeAfterLocationComparison): {
  label: string
  tone: BadgeTone
} {
  switch (comparison.status) {
    case 'MATCHED':
      return { label: 'Same location range', tone: 'success' }
    case 'OUTSIDE_RANGE':
      return { label: 'Outside allowed range', tone: 'warning' }
    case 'MISSING_BEFORE_PHOTO':
      return { label: 'Awaiting before photo', tone: 'neutral' }
    case 'MISSING_AFTER_PHOTO':
      return { label: 'Awaiting after photo', tone: 'neutral' }
    default:
      return { label: 'GPS missing on photo', tone: 'warning' }
  }
}

export const BeforeAfterLocationCard: React.FC<BeforeAfterLocationCardProps> = ({
  comparison,
  siteLatitude,
  siteLongitude,
  googleMapsUrl,
  className = '',
}) => {
  const badge = comparisonBadge(comparison)
  const hasDistance = typeof comparison.distance_meters === 'number'
  const maxMeters = Math.max(1, comparison.max_radius_meters || 150)
  const fillPct = hasDistance
    ? Math.min(100, Math.max(4, Math.round((comparison.distance_meters! / maxMeters) * 100)))
    : 0
  const beforeMaps =
    typeof comparison.before_latitude === 'number' && typeof comparison.before_longitude === 'number'
      ? `https://www.google.com/maps?q=${comparison.before_latitude.toFixed(6)},${comparison.before_longitude.toFixed(6)}`
      : null
  const afterMaps =
    typeof comparison.after_latitude === 'number' && typeof comparison.after_longitude === 'number'
      ? `https://www.google.com/maps?q=${comparison.after_latitude.toFixed(6)},${comparison.after_longitude.toFixed(6)}`
      : null

  return (
    <section
      aria-label="Before and after location comparison"
      className={`space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 text-xs ${className}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-medium text-[var(--ls-ink)]">
            Before and after location match
          </h3>
          <p className="mt-0.5 text-[var(--ls-muted)]">{comparison.summary}</p>
        </div>
        <StatusBadge size="sm" label={badge.label} tone={badge.tone} />
      </div>

      {hasDistance ? (
        <div className="space-y-1.5 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3">
          <div className="flex items-baseline justify-between gap-2">
            <span className="text-[var(--ls-muted)]">Distance between photos</span>
            <span className="font-mono text-sm font-medium tabular-nums text-[var(--ls-ink)]">
              {comparison.distance_meters!.toFixed(1)} m / {Math.round(maxMeters)} m limit
            </span>
          </div>
          <div
            className="h-2 w-full overflow-hidden rounded-full bg-[var(--ls-divider)]"
            role="meter"
            aria-label="Before to after photo distance relative to allowed range"
            aria-valuemin={0}
            aria-valuemax={Math.round(maxMeters)}
            aria-valuenow={Math.round(comparison.distance_meters!)}
          >
            <div
              className={`h-full rounded-full transition-[transform,opacity] duration-200 ${
                comparison.status === 'MATCHED' ? 'bg-emerald-700' : 'bg-amber-600'
              }`}
              style={{ width: `${fillPct}%` }}
            />
          </div>
          <div className="flex justify-between font-mono text-[11px] tabular-nums text-[var(--ls-muted)]">
            <span>0 m (exact spot)</span>
            <span>{Math.round(maxMeters)} m max</span>
          </div>
        </div>
      ) : null}

      <dl className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3">
          <dt className="flex items-center justify-between gap-2 text-[var(--ls-muted)]">
            <span>Before photo</span>
            <span className="font-mono text-[11px]">
              {formatSourceLabel(comparison.before_source)}
            </span>
          </dt>
          <dd className="mt-1 font-mono text-xs tabular-nums text-[var(--ls-ink)]">
            {formatCoord(comparison.before_latitude, comparison.before_longitude)}
          </dd>
          {comparison.before_filename ? (
            <p className="mt-1 truncate text-[11px] text-[var(--ls-muted)]">
              {comparison.before_filename}
              {beforeMaps ? (
                <a
                  href={beforeMaps}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="ml-2 text-[var(--ls-brand)] underline"
                >
                  Map
                </a>
              ) : null}
            </p>
          ) : null}
        </div>

        <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3">
          <dt className="flex items-center justify-between gap-2 text-[var(--ls-muted)]">
            <span>After photo</span>
            <span className="font-mono text-[11px]">
              {formatSourceLabel(comparison.after_source)}
            </span>
          </dt>
          <dd className="mt-1 font-mono text-xs tabular-nums text-[var(--ls-ink)]">
            {formatCoord(comparison.after_latitude, comparison.after_longitude)}
          </dd>
          {comparison.after_filename ? (
            <p className="mt-1 truncate text-[11px] text-[var(--ls-muted)]">
              {comparison.after_filename}
              {afterMaps ? (
                <a
                  href={afterMaps}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="ml-2 text-[var(--ls-brand)] underline"
                >
                  Map
                </a>
              ) : null}
            </p>
          ) : null}
        </div>
      </dl>

      {typeof siteLatitude === 'number' && typeof siteLongitude === 'number' ? (
        <p className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--ls-divider)] pt-2 text-[11px] text-[var(--ls-muted)]">
          <span>
            Reference site coordinates:{' '}
            <span className="font-mono tabular-nums text-[var(--ls-ink)]">
              {siteLatitude.toFixed(6)}, {siteLongitude.toFixed(6)}
            </span>
          </span>
          {googleMapsUrl ? (
            <a
              href={googleMapsUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="text-[var(--ls-brand)] underline"
            >
              Open site pin
            </a>
          ) : null}
        </p>
      ) : null}
    </section>
  )
}
