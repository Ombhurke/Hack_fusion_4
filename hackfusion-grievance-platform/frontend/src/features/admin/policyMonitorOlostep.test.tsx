import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { PolicyMonitorPanel } from './PolicyMonitorPanel'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const review = {
  review_id: 'r1', source_id: 'nanded:abc', source_name: 'Water timing circular', jurisdiction: 'Nanded, Maharashtra', title: 'Water timing circular',
  source_url: 'https://nanded.gov.in/n/1', status: 'pending', publish_state: 'unpublished', version: 1, diff_summary: '+3 added', added_lines: [], removed_lines: [],
  low_confidence_ocr: false, affected_department_codes: [], affected_active_grievance_count: 0, impact_summary: 'Not calculated.', detected_at: '2026-12-30T00:00:00Z',
  facts: {
    change_kind: 'new', title: 'Water timing circular', issuing_authority: 'Nanded District Administration', publication_date: '2026-12-12', effective_date: null,
    extract: 'x', document_hash: 'a'.repeat(64), confidence: 0.8, read_through: 'olostep', blocking_issues: [], warnings: ['No effective date was found.'],
  },
}

function serve({ olostep = true, lab = true, discover = new Response('{}') }: { olostep?: boolean; lab?: boolean; discover?: Response } = {}) {
  const mock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    const json = (body: unknown) => new Response(JSON.stringify(body))
    if (url.endsWith('/discover')) return discover
    if (url.endsWith('/health')) return json({ circuit_breaker_state: 'closed', monitoring_enabled: true, publication_enabled: true, olostep_enabled: olostep, lab_dataset_authoritative: lab })
    if (url.endsWith('/sources')) return json([
      { source_id: 'nanded', name: 'Nanded notices', jurisdiction: 'Nanded', authority_tier: 2, health_status: 'healthy' },
      { source_id: 'nanded:abc', parent_source_id: 'nanded', name: 'Water timing circular', jurisdiction: 'Nanded', authority_tier: 2, health_status: 'healthy' },
    ])
    return json(url.includes('/reviews') ? [review] : [])
  })
  vi.stubGlobal('fetch', mock)
  return mock
}

describe('policy monitor with Olostep', () => {
  it('searches one registered source and reports the result and cost', async () => {
    const mock = serve({ discover: new Response(JSON.stringify({ found: 3, created_review_ids: ['r1'], already_known: 1, ignored: 0, unreadable: 1, credits_used_today: 17, daily_credit_limit: 100 })) })
    render(<PolicyMonitorPanel />)
    fireEvent.click(await screen.findByRole('button', { name: 'Find notices: Nanded notices' }))
    await screen.findByText('1 new for review, 1 already known, 1 could not be read. Olostep credits today: 17 of 100.')
    expect(mock.mock.calls.some(([url]) => String(url).endsWith('/sources/nanded/discover'))).toBe(true)
    expect(screen.getAllByRole('button', { name: /^Find notices/ })).toHaveLength(1)
  })
  it('shows the facts as unverified and blocks publishing while the lab dataset is authoritative', async () => {
    serve()
    render(<PolicyMonitorPanel />)
    await screen.findByText('Nanded District Administration')
    expect(screen.getByText('No effective date was found.')).toBeInTheDocument()
    expect(screen.getByText(/Check the original before you decide/)).toBeInTheDocument()
    expect(screen.getByText(/lab dataset is the authoritative policy/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve & Publish' })).toBeDisabled()
  })
  it('allows approval once the lab dataset is not authoritative', async () => {
    serve({ lab: false })
    render(<PolicyMonitorPanel />)
    expect(await screen.findByRole('button', { name: 'Approve & Publish' })).toBeEnabled()
  })
  it('offers no search while Olostep is off, and shows a refusal', async () => {
    serve({ olostep: false })
    const { unmount } = render(<PolicyMonitorPanel />)
    await screen.findByText('Nanded notices')
    expect(screen.queryByRole('button', { name: /^Find notices/ })).toBeNull()
    unmount()
    serve({ discover: new Response(JSON.stringify({ detail: 'The daily Olostep credit limit is reached.' }), { status: 429 }) })
    render(<PolicyMonitorPanel />)
    fireEvent.click(await screen.findByRole('button', { name: /^Find notices/ }))
    await waitFor(() => expect(screen.getByText('The daily Olostep credit limit is reached.')).toBeInTheDocument())
  })
})
