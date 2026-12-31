import type { SharedDomainEvent } from './agenticApi'
import { WORKFLOW_STATIONS, workflowStage, type StationId } from './agenticEventMapper'

const FILL_SECONDS = 0.7
const ROUTE_SECONDS = 0.45
/** A case is left for a busier one only after this long without a workflow event. */
const QUIET_MS = 20_000

export interface StageProgress { fill: number; route: number }

/**
 * Plays confirmed stages one after another: a stage fills, then its route, then the next stage.
 * It only decides the order in which recorded completions are shown, never what is complete.
 */
export function createPlayback() {
  const stages = WORKFLOW_STATIONS.map(({ id }) => ({ id, fill: 0, route: 0 }))
  let activeCase: string | null = null

  return {
    stage: (id: StationId): StageProgress => {
      const { fill, route } = stages.find((s) => s.id === id)!
      return { fill, route }
    },
    /** Returns the stages that finished filling in this step. */
    step(caseId: string | null, isComplete: (id: StationId) => boolean, seconds: number): StationId[] {
      if (caseId !== activeCase) for (const s of stages) s.fill = s.route = 0
      activeCase = caseId
      const finished: StationId[] = []
      stages.forEach((s, i) => {
        if (!isComplete(s.id)) {
          s.fill = s.route = 0
          return
        }
        const before = stages[i - 1]
        if (before && isComplete(before.id) && before.route < 1) return
        if (s.fill < 1) {
          s.fill = Math.min(1, s.fill + seconds / FILL_SECONDS)
          if (s.fill === 1) finished.push(s.id)
          if (seconds !== Infinity) return
        }
        s.route = Math.min(1, s.route + seconds / ROUTE_SECONDS)
      })
      return finished
    },
  }
}

/** The case to show when nobody chose one. Events are in time order, oldest first. */
export function followLiveCase(events: readonly SharedDomainEvent[], shownIds: readonly string[]): string | null {
  const shown = new Set(shownIds)
  let current: string | null = null
  let last = 0
  for (const event of events) {
    const id = event.grievance_id
    if (!id || !shown.has(id) || !workflowStage(event)) continue
    const at = Date.parse(event.occurred_at)
    if (current !== null && id !== current && at - last <= QUIET_MS) continue
    current = id
    last = at
  }
  return current
}
