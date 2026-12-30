import { createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { WorkOrderDecisionCard } from '../src/features/officer-portal/WorkOrderDecisionCard'
import type { V4CoordinationSnapshotDto } from '../src/features/v4-portals/v4ApiClient'

const snapshot = {
  workOrderTaskId: 'inspect-1', workOrderTitle: 'Inspect the water supply',
  workOrderStatus: 'PLANNED', workOrderRevision: 4, epoch: 2,
} as V4CoordinationSnapshotDto

createRoot(document.getElementById('fixture')!).render(
  createElement(WorkOrderDecisionCard, {
    caseId: 'case-1', role: 'officer', authToken: 'test-session', snapshot,
    hasOfficer: false, onDecided: () => {},
  }),
)
