import { useCallback, useEffect, useRef, useState } from 'react'
import {
  fetchBriefing,
  fetchCity,
  fetchIncidents,
  fetchOverview,
  fetchTimeline,
  OperationsApiError,
  type Briefing,
  type City,
  type IncidentList,
  type OperationsEvent,
  type Overview,
  type SyncStatus,
} from './operationsApi'

export const POLL_MS = 4_000
export const RESYNC_MS = 30_000
const MAX_BACKOFF_MS = 120_000
const MAX_EVENTS = 500
const PAGE = 200

/** Merge by event id, keep server order (time, then id) and the newest records only. */
export function mergeEvents(current: OperationsEvent[], incoming: OperationsEvent[], max = MAX_EVENTS) {
  const byId = new Map(current.map((e) => [e.event_id, e]))
  const added = incoming.filter((e) => !byId.has(e.event_id))
  for (const e of incoming) byId.set(e.event_id, e)
  const events = [...byId.values()].sort(
    (a, b) => Date.parse(a.occurred_at) - Date.parse(b.occurred_at) || (a.event_id < b.event_id ? -1 : 1),
  )
  return { events: events.slice(-max), added }
}

export const cursorOf = (e: OperationsEvent) => `${e.occurred_at}|${e.event_id}`

export const backoffMs = (failures: number) => Math.min(POLL_MS * 2 ** failures, MAX_BACKOFF_MS)

/** How far the displayed state can be trusted, from the last confirmed sync. */
export function feedStatus(lastSyncedAt: number | null, failures: number, now: number): SyncStatus {
  if (lastSyncedAt === null) return failures ? 'unavailable' : 'delayed'
  const age = now - lastSyncedAt
  if (failures && age > MAX_BACKOFF_MS) return 'failed'
  if (age > 90_000) return 'stale'
  return failures || age > 30_000 ? 'delayed' : 'live'
}

interface Snapshot {
  city: City | null
  overview: Overview | null
  incidents: IncidentList | null
  briefing: Briefing | null
}

const EMPTY: Snapshot = { city: null, overview: null, incidents: null, briefing: null }

/**
 * Initial load, then cursor polling. A periodic full read picks up records that were
 * written late with an older timestamp, which a forward cursor alone would miss.
 */
export function useOperationsFeed({ enabled, paused, onNewEvents, watch }: {
  enabled: boolean
  paused: boolean
  onNewEvents?: (events: OperationsEvent[]) => void
  /** Tracking reference of a case to read again on every poll, because a delivery updates its old record. */
  watch?: { readonly current: string | null }
}) {
  const [snapshot, setSnapshot] = useState<Snapshot>(EMPTY)
  const [events, setEvents] = useState<OperationsEvent[]>([])
  const [lastSyncedAt, setLastSyncedAt] = useState<number | null>(null)
  const [failures, setFailures] = useState(0)
  const [errors, setErrors] = useState<string[]>([])
  const [denied, setDenied] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const [clock, setClock] = useState(() => Date.now())

  const eventsRef = useRef<OperationsEvent[]>([])
  const lastFullRef = useRef(0)
  const failuresRef = useRef(0)
  const runningRef = useRef<AbortController | null>(null)
  const notifyRef = useRef(onNewEvents)
  useEffect(() => { notifyRef.current = onNewEvents }, [onNewEvents])

  const sync = useCallback(async (full: boolean) => {
    if (runningRef.current) return
    const controller = new AbortController()
    runningRef.current = controller
    const { signal } = controller
    setSyncing(true)
    const problems: string[] = []
    const first = eventsRef.current.length === 0
    let refused = false
    const note = (label: string, reason: unknown) => {
      if (reason instanceof OperationsApiError && [401, 403].includes(reason.status)) refused = true
      problems.push(`${label}: ${reason instanceof Error ? reason.message : 'request failed'}`)
    }
    try {
      const incoming: OperationsEvent[] = []
      try {
        const newest = eventsRef.current.at(-1)
        if (newest) {
          let after = cursorOf(newest)
          for (let page = 0; page < 5; page += 1) {
            const result = await fetchTimeline({ after, limit: PAGE }, signal)
            incoming.push(...result.events)
            const last = result.events.at(-1)
            if (!result.has_more || !last) break
            after = cursorOf(last)
          }
        }
        if (full || !newest) incoming.push(...(await fetchTimeline({ limit: PAGE }, signal)).events)
        if (watch?.current) incoming.push(...(await fetchTimeline({ grievance: watch.current, limit: PAGE }, signal)).events)
      } catch (reason) {
        note('Timeline', reason)
      }
      if (signal.aborted) return
      const merged = mergeEvents(eventsRef.current, incoming)
      const before = new Map(eventsRef.current.map((e) => [e.event_id, JSON.stringify(e)]))
      if (merged.events.some((e) => before.get(e.event_id) !== JSON.stringify(e))) {
        eventsRef.current = merged.events
        setEvents(merged.events)
        if (!first && merged.added.length) notifyRef.current?.(merged.added)
      }
      if (full || first || merged.added.length) {
        const [city, overview, incidents, briefing] = await Promise.allSettled([
          fetchCity(signal), fetchOverview(signal), fetchIncidents(signal), fetchBriefing(signal),
        ])
        if (signal.aborted) return
        if (city.status === 'rejected') note('City', city.reason)
        if (overview.status === 'rejected') note('Metrics', overview.reason)
        if (incidents.status === 'rejected') note('Incidents', incidents.reason)
        if (briefing.status === 'rejected') note('Briefing', briefing.reason)
        // A failed part keeps its last confirmed value; the sync status shows its age.
        setSnapshot((old) => ({
          city: city.status === 'fulfilled' ? city.value : old.city,
          overview: overview.status === 'fulfilled' ? overview.value : old.overview,
          incidents: incidents.status === 'fulfilled' ? incidents.value : old.incidents,
          briefing: briefing.status === 'fulfilled' ? briefing.value : old.briefing,
        }))
        if (!problems.length) lastFullRef.current = Date.now()
      }
      failuresRef.current = problems.length ? failuresRef.current + 1 : 0
      setFailures(failuresRef.current)
      setErrors(problems)
      setDenied(refused)
      setClock(Date.now())
      if (!problems.length) setLastSyncedAt(Date.now())
    } finally {
      if (runningRef.current === controller) {
        runningRef.current = null
        setSyncing(false)
      }
    }
  }, [watch])

  useEffect(() => {
    if (!enabled || paused || denied) return
    let timer = 0
    let stopped = false
    const loop = async () => {
      if (document.visibilityState === 'visible') await sync(Date.now() - lastFullRef.current >= RESYNC_MS)
      if (!stopped) timer = window.setTimeout(() => void loop(), backoffMs(failuresRef.current))
    }
    const wake = () => {
      if (document.visibilityState !== 'visible') return
      window.clearTimeout(timer)
      void loop()
    }
    void loop()
    document.addEventListener('visibilitychange', wake)
    window.addEventListener('online', wake)
    return () => {
      stopped = true
      window.clearTimeout(timer)
      runningRef.current?.abort()
      runningRef.current = null
      document.removeEventListener('visibilitychange', wake)
      window.removeEventListener('online', wake)
    }
  }, [enabled, paused, denied, sync])

  // Age the status even when no request completes.
  useEffect(() => {
    const timer = window.setInterval(() => setClock(Date.now()), 5000)
    return () => window.clearInterval(timer)
  }, [])

  return {
    ...snapshot,
    events,
    lastSyncedAt,
    errors,
    denied,
    syncing,
    status: feedStatus(lastSyncedAt, failures, clock),
    refresh: useCallback(() => {
      setDenied(false)
      return sync(true)
    }, [sync]),
  }
}
