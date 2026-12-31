import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ModelConfidence } from '../department-ai/components/ModelConfidence'
import { AdminExecutionExplorerPage } from './AdminExecutionExplorerPage'
import { fetchExecutionDetail, fetchExecutions } from './executionExplorerApi'

vi.mock('../admin/useAdminSessionGate', () => ({
  useAdminSessionGate: () => ({ status: 'authorized', email: 'admin@example.test' }),
}))
vi.mock('../department-ai/api', () => ({ fetchAdminAiCatalog: async () => ({ departments: [] }) }))
vi.mock('./executionExplorerApi', () => ({
  fetchExecutions: vi.fn(),
  fetchExecutionDetail: vi.fn(),
}))

const run = {
  run_id: 'test-run',
  workflow_name: 'classification',
  status: 'COMPLETED',
  outcome: 'completed',
  classification_confidence: 0.837,
}

describe('Admin model confidence', () => {
  it('shows the score returned on each refresh, including zero and missing values', async () => {
    const list = vi.mocked(fetchExecutions, { partial: true, deep: true })
    list.mockResolvedValueOnce({ items: [run] })
      .mockResolvedValueOnce({ items: [{ ...run, classification_confidence: 0 }] })
      .mockResolvedValueOnce({ items: [{ ...run, classification_confidence: null }] })
    render(<AdminExecutionExplorerPage />)
    expect(await screen.findByText('83.7%')).toBeVisible()
    const refresh = screen.getByRole('button', { name: 'Refresh' })
    fireEvent.click(refresh)
    expect(await screen.findByText('0%')).toBeVisible()
    expect(screen.queryByText('83.7%')).toBeNull()
    fireEvent.click(refresh)
    expect(await screen.findByText('No model score available')).toBeInTheDocument()
    expect(screen.queryByText('0%')).toBeNull()
  })

  it('keeps different attempts separate and never scores a human event from raw payload', async () => {
    const event = {
      event_type: 'grievance.classification_needs_review',
      actor_kind: 'agent',
      safe_payload: {},
    }
    vi.mocked(fetchExecutionDetail, { partial: true, deep: true }).mockResolvedValueOnce({
      run,
      graph_nodes: [],
      graph_edges: [],
      missing_telemetry: [],
      report: { elapsed_ms: 2 },
      timeline: [
        { ...event, event_id: 'a', classification_confidence: 0.461 },
        { ...event, event_id: 'b', classification_confidence: 0.837 },
        { ...event, event_id: 'c', actor_kind: 'officer', safe_payload: { confidence: 1 } },
      ],
    })
    render(<AdminExecutionExplorerPage selectedRunId={run.run_id} />)
    const timeline = (await screen.findByText('Chronological Timeline')).closest('section')!
    const events = within(timeline).getAllByRole('listitem')
    expect(within(events[0]).getByText('46.1%')).toBeVisible()
    expect(within(events[1]).getByText('83.7%')).toBeVisible()
    expect(within(events[2]).queryByText(/%/)).toBeNull()
  })

  it.each([NaN, Infinity, -0.1, 1.1, null, undefined])('hides invalid value %s', (value) => {
    render(<ModelConfidence value={value} />)
    expect(screen.getByText('No model score available')).toBeInTheDocument()
    expect(screen.queryByText(/%/)).toBeNull()
  })
})
