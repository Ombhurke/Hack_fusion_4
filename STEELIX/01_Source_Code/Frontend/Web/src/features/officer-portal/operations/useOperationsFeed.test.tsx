import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import * as api from './operationsApi'
import type { TimelinePage } from './operationsApi'
import { event } from './testData'
import { useOperationsFeed } from './useOperationsFeed'

vi.mock('./operationsApi', async (importOriginal) => ({
  ...await importOriginal<typeof import('./operationsApi')>(),
  fetchTimeline: vi.fn(), fetchCity: vi.fn(async () => null), fetchOverview: vi.fn(async () => null),
  fetchIncidents: vi.fn(async () => null), fetchBriefing: vi.fn(async () => null),
}))
const timeline = vi.mocked(api.fetchTimeline)
const page = (events: TimelinePage['events']) => ({ events, has_more: false }) as TimelinePage
beforeEach(() => { timeline.mockReset() })

it('shows a delivery update to a message that is already on screen', async () => {
  const sent = event({ event_type: 'CITIZEN_COMPLETED', delivery_status: 'SENT' })
  timeline.mockResolvedValue(page([sent]))
  const onNewEvents = vi.fn()
  const { result } = renderHook(() => useOperationsFeed({ enabled: true, paused: false, onNewEvents }))
  await waitFor(() => expect(result.current.events).toEqual([sent]))
  const same = result.current.events
  await act(() => result.current.refresh())
  expect(result.current.events).toBe(same)
  timeline.mockResolvedValue(page([{ ...sent, delivery_status: 'DELIVERED' }]))
  await act(() => result.current.refresh())
  expect(result.current.events[0].delivery_status).toBe('DELIVERED')
  expect(onNewEvents).not.toHaveBeenCalled()
})

it('reads the watched grievance again on every poll', async () => {
  vi.useFakeTimers()
  try {
    timeline.mockImplementation(async (q) => page(q.after ? [] : [event({ event_id: 'x', delivery_status: q.grievance ? 'DELIVERED' : 'SENT' })]))
    const watch = { current: 'LS-SYNTH-1' }
    const { result } = renderHook(() => useOperationsFeed({ enabled: true, paused: false, watch }))
    await act(() => vi.advanceTimersByTimeAsync(10))
    await act(() => vi.advanceTimersByTimeAsync(4100))
    expect(timeline).toHaveBeenCalledWith({ grievance: 'LS-SYNTH-1', limit: 200 }, expect.anything())
    expect(result.current.events.map((e) => e.delivery_status)).toEqual(['DELIVERED'])
  } finally { vi.useRealTimers() }
})
