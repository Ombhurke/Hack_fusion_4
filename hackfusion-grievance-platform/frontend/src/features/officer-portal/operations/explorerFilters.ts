import type { TimelineQuery } from './operationsApi'

export interface ExplorerFilters {
  grievance: string
  department_id: string
  category: string
  event_type: string
  status: string
  severity: string
  correlation_id: string
  workflow_id: string
  from: string
  to: string
}
export const NO_EXPLORER_FILTERS: ExplorerFilters = {
  grievance: '', department_id: '', category: '', event_type: '', status: '', severity: '', correlation_id: '', workflow_id: '', from: '', to: '',
}

export function toQuery({ from, to, ...rest }: ExplorerFilters): TimelineQuery {
  return {
    ...rest,
    date_from: from ? new Date(`${from}T00:00:00`).toISOString() : undefined,
    date_to: to ? new Date(`${to}T23:59:59.999`).toISOString() : undefined,
  }
}
