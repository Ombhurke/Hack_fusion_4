import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { forwardGeocodeAddress } from '../../../services/loksunoApi'
import { clearLocationCache, useCaseLocations } from './caseLocations'
import { MAPS } from './cityMap'
import { mapOf, placeCases } from './cityModel'
import { cityCase } from './testData'

vi.mock('../../../services/loksunoApi', () => ({ forwardGeocodeAddress: vi.fn() }))
const lookup = vi.mocked(forwardGeocodeAddress)
type Answer = Awaited<ReturnType<typeof forwardGeocodeAddress>>
const answer = (latitude: number, longitude: number) => ({ results: [{ latitude, longitude }] }) as Answer
const [hazur, sggs, nanded] = MAPS
const noPin = (id: string, area_label: string | null) => cityCase({ grievance_id: id, area_label })

beforeEach(() => { lookup.mockReset(); clearLocationCache() })

it('pins a case without an exact place on the map that holds its written address', async () => {
  lookup.mockImplementation(async ({ query }) => (/vazirabad/i.test(query) ? answer(19.15, 77.3) : answer(19.1127, 77.2935)))
  const cases = [noPin('a', 'Vazirabad, Nanded'), noPin('b', 'Vishnupuri, Nanded'), noPin('c', null)]
  const { result } = renderHook(() => useCaseLocations(cases, true))
  await waitFor(() => expect(result.current.located.size).toBe(2))
  const { located } = result.current
  expect(cases.map((c) => mapOf(c, located))).toEqual([nanded, sggs, null])
  expect(placeCases(cases, nanded, located).placed.map((p) => [p.record.grievance_id, p.approximate, p.anchor.id])).toEqual([['a', true, '']])
  expect(placeCases(cases, hazur, located).placed).toEqual([])
  expect(lookup).toHaveBeenCalledTimes(2)
})

it('keeps the place that the citizen confirmed, and rejects a match in another district', async () => {
  lookup.mockResolvedValue(answer(18.52, 73.85))
  const exact = cityCase({ grievance_id: 'x', area_label: 'Vazirabad', position: { latitude: 19.1127, longitude: 77.2935, accuracy_metres: 9 } })
  const cases = [exact, noPin('far', 'Station Road')]
  const { result } = renderHook(() => useCaseLocations(cases, true))
  await waitFor(() => expect(lookup).toHaveBeenCalledTimes(1))
  await act(async () => {})
  expect(result.current.located.size).toBe(0)
  expect(placeCases(cases, sggs, new Map([['x', { latitude: 19.15, longitude: 77.3 }]])).placed.map((p) => p.approximate)).toEqual([false])
})

it('pins a grievance that arrives later, and looks up each address once', async () => {
  lookup.mockResolvedValue(answer(19.15, 77.3))
  const first = [noPin('a', 'Vazirabad')]
  const { result, rerender } = renderHook(({ cases }) => useCaseLocations(cases, true), { initialProps: { cases: first } })
  await waitFor(() => expect(result.current.located.has('a')).toBe(true))
  rerender({ cases: [...first, noPin('b', 'Vazirabad')] })
  await waitFor(() => expect(result.current.located.has('b')).toBe(true))
  expect(lookup).toHaveBeenCalledTimes(1)
})

it('does not repeat a failed lookup at once, but tries again later', async () => {
  vi.useFakeTimers()
  try {
    lookup.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(answer(19.15, 77.3))
    const { result, rerender } = renderHook(({ cases }) => useCaseLocations(cases, true), { initialProps: { cases: [noPin('a', 'Vazirabad')] } })
    await act(() => vi.advanceTimersByTimeAsync(50))
    rerender({ cases: [noPin('a', 'Vazirabad')] })
    await act(() => vi.advanceTimersByTimeAsync(50))
    expect(lookup).toHaveBeenCalledTimes(1)
    await act(() => vi.advanceTimersByTimeAsync(61_000))
    rerender({ cases: [noPin('a', 'Vazirabad')] })
    await act(() => vi.advanceTimersByTimeAsync(50))
    expect(result.current.located.size).toBe(1)
  } finally { vi.useRealTimers() }
})
