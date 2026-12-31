import { useEffect, useMemo, useRef, useState } from 'react'
import { forwardGeocodeAddress } from '../../../services/loksunoApi'
import type { CityCase } from './operationsApi'

export interface Spot { latitude: number; longitude: number }
/** Approximate places, by grievance id. A case with a place that the citizen confirmed is never in it. */
export type LocatedCases = ReadonlyMap<string, Spot>
export const NONE_LOCATED: LocatedCases = new Map()

const BATCH = 8
const RETRY_MS = 60_000
/** Every map shares one answer for each written address, so a poll never looks it up again. */
const ANSWERS = new Map<string, Spot | null>()
const FAILED_AT = new Map<string, number>()
export const clearLocationCache = () => { ANSWERS.clear(); FAILED_AT.clear() }

/** Nanded District bounding box for rejecting wrong-city geocode hits. */
const DISTRICT_FILTER_BOUNDS = {
  minLat: 18.2,
  maxLat: 20.1,
  minLon: 76.8,
  maxLon: 78.6,
}

export function isWithinDistrict(lat: number, lon: number): boolean {
  return (
    Number.isFinite(lat) &&
    Number.isFinite(lon) &&
    lat >= DISTRICT_FILTER_BOUNDS.minLat &&
    lat <= DISTRICT_FILTER_BOUNDS.maxLat &&
    lon >= DISTRICT_FILTER_BOUNDS.minLon &&
    lon <= DISTRICT_FILTER_BOUNDS.maxLon
  )
}

function buildSearchQuery(c: CityCase): string | null {
  const area = (c.area_label ?? '').trim()
  const taluka = (c.taluka ?? 'Nanded').trim()
  if (!area) return null
  const cleaned = area.replace(/\([^)]*\)/g, '').replace(/\s+/g, ' ').trim()
  if (!cleaned) return null
  if (/nanded/i.test(cleaned)) return cleaned.slice(0, 140)
  return `${cleaned}, ${taluka}, Nanded, Maharashtra, India`.slice(0, 160)
}

/**
 * Looks up the written address of each case that has no confirmed place. The server caches the
 * answers. A protected case has no address here, so it is never looked up.
 */
export function useCaseLocations(cases: CityCase[], enabled: boolean): { located: LocatedCases; busy: boolean } {
  const [answers, setAnswers] = useState<ReadonlyMap<string, Spot | null>>(() => new Map(ANSWERS))
  const [busy, setBusy] = useState(false)
  const running = useRef(false)

  useEffect(() => {
    if (!enabled || running.current) return
    const queries = [...new Set(cases.filter((c) => !c.position).map(buildSearchQuery))]
      .filter((q): q is string => q !== null && !ANSWERS.has(q) && Date.now() - (FAILED_AT.get(q) ?? -Infinity) > RETRY_MS)
      .slice(0, BATCH)
    if (!queries.length) return
    running.current = true
    void (async () => {
      setBusy(true)
      for (const query of queries) {
        try {
          const top = (await forwardGeocodeAddress({ query, language: 'en', limit: 1 })).results?.[0]
          ANSWERS.set(query, top && isWithinDistrict(top.latitude, top.longitude) ? { latitude: top.latitude, longitude: top.longitude } : null)
        } catch {
          FAILED_AT.set(query, Date.now())
        }
      }
      running.current = false
      setBusy(false)
      setAnswers(new Map(ANSWERS))
    })()
  }, [cases, enabled, answers])

  const located = useMemo(() => new Map(cases.flatMap((c): [string, Spot][] => {
    const query = c.position ? null : buildSearchQuery(c)
    const spot = query ? answers.get(query) : null
    return spot ? [[c.grievance_id, spot]] : []
  })), [cases, answers])
  return { located, busy }
}
