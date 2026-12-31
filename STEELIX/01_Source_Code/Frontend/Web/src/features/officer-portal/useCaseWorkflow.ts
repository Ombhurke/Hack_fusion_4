import { useEffect, useRef, useState } from 'react'
import { getCurrentAccessToken } from '../../services/authService'
import { fetchCaseCoordination, type V4CoordinationSnapshotDto } from '../v4-portals/v4ApiClient'

const EVERY_MS = 8_000

/**
 * The V4 workflow of the case on screen, read again after each sync of the live feed, so it stops
 * when the feed is paused or the page is hidden. Reading it changes nothing.
 */
export function useCaseWorkflow(caseId: string | null, syncedAt: number | null): V4CoordinationSnapshotDto | null {
  const [held, setHeld] = useState<{ id: string; snap: V4CoordinationSnapshotDto } | null>(null)
  const reading = useRef<string | null>(null)
  const last = useRef<{ id: string; at: number } | null>(null)
  const denied = useRef(new Set<string>())

  useEffect(() => {
    if (!caseId || syncedAt === null || reading.current === caseId || denied.current.has(caseId)) return
    if (last.current?.id === caseId && Date.now() - last.current.at < EVERY_MS) return
    reading.current = caseId
    last.current = { id: caseId, at: Date.now() }
    void (async () => {
      const authToken = await getCurrentAccessToken()
      if (authToken) {
        let result = await fetchCaseCoordination({ role: 'officer', caseId, authToken })
        if (!result.ok && result.kind === 'forbidden') result = await fetchCaseCoordination({ role: 'admin', caseId, authToken })
        // A failed read keeps the last confirmed answer.
        if (result.ok) { if (reading.current === caseId) setHeld({ id: caseId, snap: result.data }) }
        else if (result.kind === 'forbidden') denied.current.add(caseId)
      }
    })().catch(() => undefined).finally(() => { if (reading.current === caseId) reading.current = null })
  }, [caseId, syncedAt])

  return held && held.id === caseId ? held.snap : null
}
