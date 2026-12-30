import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { V4CoordinationSnapshotDto } from '../v4-portals/v4ApiClient'
import { WorkOrderDecisionCard } from './WorkOrderDecisionCard'

const snapshot = (extra: Partial<V4CoordinationSnapshotDto> = {}) => ({
  workOrderTaskId: 'wo-1', workOrderTitle: 'Inspect the leak', workOrderStatus: 'PLANNED', workOrderRevision: 2,
  epoch: 3, workOrderBlockerReasons: ['NO_CITIZEN_PHOTO_AT_INTAKE'], ...extra,
}) as V4CoordinationSnapshotDto

const show = (extra: Partial<V4CoordinationSnapshotDto> = {}, hasOfficer = true) => {
  const onDecided = vi.fn()
  render(<WorkOrderDecisionCard caseId="case-1" role="officer" authToken="t" snapshot={snapshot(extra)} hasOfficer={hasOfficer} onDecided={onDecided} />)
  return onDecided
}
const answer = (status: number, body: unknown) => vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(body), { status }))
const approve = () => fireEvent.click(screen.getByRole('button', { name: 'Approve' }))

describe('work order approval', () => {
  afterEach(() => { cleanup(); vi.restoreAllMocks() })

  it('sends the decision for the exact revision that the officer saw', async () => {
    const fetchSpy = answer(200, { status: 'APPROVED_FOR_DISPATCH' })
    const onDecided = show()
    approve()
    await waitFor(() => expect(onDecided).toHaveBeenCalledTimes(1))
    expect(String(fetchSpy.mock.calls[0][0])).toContain('/v4/workspace/officer/cases/case-1/work-order/decision')
    expect(JSON.parse(String(fetchSpy.mock.calls[0][1]?.body))).toEqual({
      taskId: 'wo-1', expectedTaskRevision: 2, expectedEpoch: 3, decision: 'APPROVE', rationale: 'Approved field inspection and policy-permitted contact with a verified worker.',
    })
    expect(fetchSpy).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('button', {name: 'Approve'})).toBeNull()
    expect(screen.getByRole('status')).toHaveTextContent('Work order approved')
  })
  it('requires a reason for changes', () => {
    const fetchSpy = answer(200, {})
    show()
    fireEvent.click(screen.getByRole('button', {name: 'Request changes'}))
    fireEvent.click(screen.getByRole('button', {name: 'Send changes'}))
    expect(screen.getByRole('alert')).toHaveTextContent('Write a short reason')
    expect(fetchSpy).not.toHaveBeenCalled()
  })
  it('never reports success when the server refuses', async () => {
    answer(409, { detail: 'Stale work order revision. Refresh and try again.' })
    const onDecided = show()
    approve()
    expect(await screen.findByRole('alert')).toHaveTextContent('Stale work order revision')
    expect(onDecided).not.toHaveBeenCalled()
  })
  it('explains self-assignment and disappears once decided', () => {
    show({}, false)
    expect(screen.getByText(/assigns this case to you/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled()
    cleanup()
    show({ workOrderStatus: 'APPROVED_FOR_DISPATCH' })
    expect(screen.queryByRole('button', {name: 'Approve'})).toBeNull()
  })
})
