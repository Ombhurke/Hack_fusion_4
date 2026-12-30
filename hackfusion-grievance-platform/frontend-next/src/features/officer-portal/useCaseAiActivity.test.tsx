import { renderHook, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { fetchStaffAiOverview, fetchStaffTriageDetail } from '../department-ai/api'
import type { DepartmentAiRunRecord } from '../department-ai/types'
import { useCaseAiActivity } from './useCaseAiActivity'

vi.mock('../department-ai/api', () => ({
  fetchStaffAiOverview: vi.fn(),
  fetchStaffTriageDetail: vi.fn(),
}))

it('isolates case runs while switching cases and when the next lookup fails', async () => {
  vi.mocked(fetchStaffTriageDetail).mockRejectedValue(new Error('no triage'))
  vi.mocked(fetchStaffAiOverview)
    .mockResolvedValueOnce({
      runs: [{ id: 'first-run' } as DepartmentAiRunRecord],
      assignments: [],
      approvals: [],
      work_items: [],
      execution_events: [{
        seq_id: 1, actor_kind: 'system', occurred_at: '2026-12-21T12:00:00Z',
        event_type: 'started', safe_payload: {}, grievance_id: 'first',
      }],
    })
    .mockRejectedValueOnce(new Error('no second case'))
  const { result, rerender } = renderHook((ref: string) => useCaseAiActivity(ref), {
    initialProps: 'LS-FIRST',
  })
  await waitFor(() => expect(result.current.aiRuns[0]?.id).toBe('first-run'))
  expect(result.current.aiExecutionEvents[0].safe_payload.grievance_id).toBe('first')
  rerender('LS-SECOND')
  expect(result.current.aiRuns).toEqual([])
  expect(result.current.aiExecutionEvents).toEqual([])
  await waitFor(() => expect(result.current.error).toBeTruthy())
  expect(result.current.aiRuns).toEqual([])
  expect(result.current.hasLoadedLive).toBe(false)
})
