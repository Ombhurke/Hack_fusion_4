import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CivicCity } from './CivicCity'
import { ExecutionDetail } from './ExecutionExplorer'
import { GrievanceInspector } from './Inspectors'
import { ManagerAgentPanel } from './ManagerAgentPanel'
import { cityCase, contractor, event, incident } from './testData'
import { POLL_MS, useOperationsFeed } from './useOperationsFeed'
import { featureAuthFetch } from '../../sharedAuthFetch'

vi.mock('../../sharedAuthFetch', () => ({ featureAuthFetch: vi.fn(), API_V1_BASE: '' }))
const fetchMock = vi.mocked(featureAuthFetch)
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
beforeEach(() => fetchMock.mockReset())
afterEach(() => { cleanup(); vi.useRealTimers() })

const noop = () => undefined
const incidentList = (items = [incident()]) => ({ generated_at: '', total: items.length, items, unavailable_sources: [], scope_truncated: false })

describe('Manager Agent panel', () => {
  const show = (items = [incident()], onChanged = vi.fn(async () => undefined)) => {
    render(<ManagerAgentPanel incidents={incidentList(items)} briefing={null} overview={null} focusId={items[0].incident_id} onSelectCase={noop} onChanged={onChanged} />)
    return onChanged
  }
  it('needs a reason, then sends one request and shows the audit reference', async () => {
    fetchMock.mockResolvedValue(json({ operation: 'RETRY_JOB', target: 'j1', occurred_at: '', audit_reference: 'abcdef1234', message: 'Job queued again.', next_step_path: null }))
    const onChanged = show()
    fireEvent.click(screen.getByRole('button', { name: 'Retry the job' }))
    const dialog = screen.getByRole('dialog')
    const confirm = within(dialog).getByRole('button', { name: 'Retry the job' })
    expect(confirm).toBeDisabled()
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Worker restarted' } })
    fireEvent.click(confirm)
    await screen.findByText(/Job queued again. Audit reference abcdef12/)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({ operation: 'RETRY_JOB', reason: 'Worker restarted' })
    expect(onChanged).toHaveBeenCalled()
  })
  it('shows a refusal from the server as a failure', async () => {
    fetchMock.mockResolvedValue(json({ detail: 'Department administrator access required.' }, 403))
    show()
    fireEvent.click(screen.getByRole('button', { name: 'Escalate' }))
    const dialog = screen.getByRole('dialog')
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Needs help' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Escalate' }))
    await screen.findByText('Department administrator access required.')
  })
  it('offers no recovery when the rules allow none, and no manual resolve for an active fault', () => {
    show([incident({ recovery_operation: null, authority_level: 3 })])
    expect(screen.queryByRole('button', { name: 'Retry the job' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Mark resolved' })).toBeNull()
    expect(screen.getByText('Needs an authorised person')).toBeInTheDocument()
  })
})

describe('city without WebGL', () => {
  it('falls back to a working 2D map and labels positions as illustrative', () => {
    const onPick = vi.fn()
    render(<CivicCity cases={[cityCase()]} crews={new Set()} selectedId={null} motion={false} onMotionChange={noop} fullscreen={false} onToggleFullscreen={noop} onPick={onPick} onClearSelection={noop} />)
    fireEvent.keyDown(screen.getByRole('button', { name: /^LS-SYNTH-1/ }), { key: 'Enter' })
    expect(onPick).toHaveBeenCalledWith({ kind: 'grievance', id: 'g1' })
    expect(screen.getByRole('button', { name: '3D view' })).toBeDisabled()
    expect(screen.getByText(/not by GPS/)).toBeInTheDocument()
  })
})

describe('grievance inspector', () => {
  it('says when there is no location and never shows a live position', () => {
    render(<GrievanceInspector record={cityCase({ location_basis: 'unavailable', area_label: null, contractor: contractor() })} execution={null} executionError={null} incidents={[]} onOpenIncident={noop} onClose={noop} />)
    expect(screen.getByText('Location unavailable')).toBeInTheDocument()
    expect(screen.getByText('Work in progress', { selector: 'dd' })).toBeInTheDocument()
    expect(screen.queryByText(/en route/i)).toBeNull()
  })
})

describe('execution detail', () => {
  it('marks stages without events and does not call an uncertain tool a success', () => {
    render(<ExecutionDetail execution={{
      generated_at: '', grievance_id: 'g1', tracking_ref: 'LS-SYNTH-1', status: 'IN_PROGRESS', events: [], history_truncated: false, unavailable_sources: [], traces: [],
      stages: [{ order: 1, key: 'received', label: 'Grievance received', state: 'recorded', first_at: null, last_at: null, event_ids: [] }, { order: 2, key: 'x', label: 'Workflow initialized', state: 'no_record', first_at: null, last_at: null, event_ids: [] }],
      receipts: [{ tool_name: 'send_message', call_id: 'c', execution_id: 'r', invoked_at: '2026-12-01T00:00:00Z', result_at: null, operation_category: 'state_changing', result_status: 'uncertain', error_detail: null, retry_history: [], authorization_status: 'Allowed' }],
    }} />)
    expect(screen.getByText('No record')).toBeInTheDocument()
    expect(screen.getByText('Uncertain')).toBeInTheDocument()
    expect(screen.queryByText('Succeeded')).toBeNull()
  })
})

describe('live feed hook', () => {
  const page = (events: unknown[]) => ({ generated_at: '', order: 'newest_first', events, next_cursor: null, has_more: false, unavailable_sources: [], scope_truncated: false })
  const Probe = ({ onNew }: { onNew: (ids: string[]) => void }) => {
    const feed = useOperationsFeed({ enabled: true, paused: false, onNewEvents: (e) => onNew(e.map((x) => x.event_id)) })
    return <p>{feed.status} {feed.events.length} {feed.denied ? 'denied' : ''}</p>
  }
  it('polls from the last event, keeps data after a failure and stops when refused', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const [a, b] = [event(), event()]
    let mode: 'first' | 'more' | 'down' | 'denied' = 'first'
    fetchMock.mockImplementation(async (path) => {
      if (mode === 'down') throw new Error('offline')
      if (mode === 'denied') return json({ detail: 'No access.' }, 403)
      if (!path.includes('/timeline')) return json({ grievances: [], metrics: [], items: [] })
      return json(page(mode === 'first' ? [a] : [b, a]))
    })
    const onNew = vi.fn()
    render(<Probe onNew={onNew} />)
    await screen.findByText(/live 1/)
    expect(onNew).not.toHaveBeenCalled()

    mode = 'more'
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS + 50))
    await screen.findByText(/live 2/)
    expect(onNew.mock.calls).toEqual([[[b.event_id]]])
    expect(fetchMock.mock.calls.some(([path]) => path.includes(`after=${encodeURIComponent(`${a.occurred_at}|${a.event_id}`)}`))).toBe(true)

    mode = 'down'
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS + 50))
    await screen.findByText(/delayed 2/)

    mode = 'denied'
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS * 2 + 50))
    await waitFor(() => expect(screen.getByText(/denied/)).toBeInTheDocument())
    const calls = fetchMock.mock.calls.length
    await act(() => vi.advanceTimersByTimeAsync(300_000))
    expect(fetchMock.mock.calls.length).toBe(calls)
  })
})
