/**
 * Local C1-C7 consumer adapters exposing honest loading/empty/forbidden/failed/stale/partial/
 * waiting/committed states for isolated role harness testing.
 */

import type { V4ConsumerAdapterState, V4HarnessCaseFixture, V4UiLoadState } from './types'

export function createAdapterState<T>(
  status: V4UiLoadState,
  data: T | null = null,
  options?: {
    errorMessage?: string | null
    correlationId?: string | null
    isSimulationFixture?: boolean
    fetchedAtIso?: string | null
    requestEpoch?: number
  },
): V4ConsumerAdapterState<T> {
  return {
    status,
    data,
    errorMessage: options?.errorMessage ?? null,
    correlationId: options?.correlationId ?? null,
    isSimulationFixture: options?.isSimulationFixture ?? true,
    fetchedAtIso: options?.fetchedAtIso ?? null,
    requestEpoch: options?.requestEpoch ?? 1,
  }
}

export function shouldAcceptAsyncResponse(
  activeKey: string,
  responseKey: string,
  activeEpoch: number,
  responseEpoch: number,
): boolean {
  return activeKey === responseKey && activeEpoch === responseEpoch
}

export function deriveCaseDisplayState(item: V4HarnessCaseFixture): V4UiLoadState {
  if (!item.connectorAvailable) return 'partial'
  if (!item.reviewerAvailable) return 'waiting'
  if (item.officialStatus === 'RESOLUTION_PENDING_REVIEW') return 'waiting'
  if (item.officialStatus === 'RESOLVED' || item.officialStatus === 'CLOSED') return 'committed'
  return 'committed'
}

export function formatUiStateBadge(state: V4UiLoadState): string {
  switch (state) {
    case 'loading':
      return 'Loading'
    case 'empty':
      return 'No records'
    case 'forbidden':
      return 'Access denied'
    case 'failed':
      return 'Request failed'
    case 'stale':
      return 'Stale — refresh required'
    case 'partial':
      return 'Partial data'
    case 'waiting':
      return 'Waiting on gate'
    case 'committed':
      return 'Committed'
  }
}
