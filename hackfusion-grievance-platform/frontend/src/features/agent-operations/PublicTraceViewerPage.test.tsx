import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { PublicTraceViewerPage } from './PublicTraceViewerPage'

describe('PublicTraceViewerPage (D1-C)', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('renders redacted public trace steps and redaction explanation', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        visibility: 'public_redacted_trace',
        title: 'Water pipeline execution trace',
        department_name: 'Water Supply Department',
        status: 'COMPLETED',
        published_at: '2026-12-22T06:00:00Z',
        expires_at: '2026-12-22T07:00:00Z',
        omitted_restricted_count: 2,
        events: [
          {
            call_id: 'c1',
            tool_name: 'knowledge.retrieve',
            allowed: true,
            policy_outcome: 'SUCCEEDED',
            visibility: 'public',
            summary: 'Retrieved public SOP reference.',
            run_id: 'demo-1',
            duration_ms: 42,
          },
        ],
      }),
    } as Response)

    render(<PublicTraceViewerPage shareToken="valid-token" />)
    await waitFor(() => {
      expect(screen.getByText('Water pipeline execution trace')).toBeInTheDocument()
    })
    expect(screen.getByText(/Public-safe view:/i)).toBeInTheDocument()
    expect(screen.getByText(/Retrieved public SOP reference\./i)).toBeInTheDocument()
    expect(screen.getByText('Water Supply Department')).toBeInTheDocument()
  })

  it('renders clear expired/revoked state on 404', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce({
      ok: false,
      status: 404,
    } as Response)

    render(<PublicTraceViewerPage shareToken="expired-token" />)
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(/invalid, revoked, or expired/i)
    })
  })

  it('supports clicking steps in the public trace viewer', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        visibility: 'public_redacted_trace',
        title: 'Multi-step trace',
        status: 'COMPLETED',
        published_at: '2026-12-22T06:00:00Z',
        expires_at: '2026-12-22T07:00:00Z',
        omitted_restricted_count: 0,
        events: [
          {
            call_id: 'c1',
            tool_name: 'knowledge.retrieve',
            allowed: true,
            policy_outcome: 'SUCCEEDED',
            visibility: 'public',
            summary: 'First public step.',
            run_id: 'demo-2',
          },
          {
            call_id: 'c2',
            tool_name: 'history.search',
            allowed: true,
            policy_outcome: 'SUCCEEDED',
            visibility: 'public',
            summary: 'Second public step.',
            run_id: 'demo-2',
          },
        ],
      }),
    } as Response)

    render(<PublicTraceViewerPage shareToken="multi-token" />)
    await waitFor(() => {
      expect(screen.getByText('First public step.')).toBeInTheDocument()
    })
    fireEvent.click(screen.getByRole('button', { name: /history\.search/i }))
    expect(screen.getByText('Second public step.')).toBeInTheDocument()
  })
})
