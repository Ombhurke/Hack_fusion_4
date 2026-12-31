import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MAPS } from './cityMap'
import { CivicCity } from './CivicCity'
import { ConfigProposalsPanel } from './ConfigProposalsPanel'
import { ControlsPanel } from './ControlsPanel'
import { ExecutionDetail } from './ExecutionExplorer'
import { ElsewherePanel, GrievanceInspector, GroupInspector } from './Inspectors'
import { ManagerAgentPanel } from './ManagerAgentPanel'
import { MetricsPanel } from './MetricsPanel'
import { cityCase, contractor, event, incident } from './testData'
import { POLL_MS, useOperationsFeed } from './useOperationsFeed'
import { featureAuthFetch } from '../../sharedAuthFetch'

vi.mock('../../sharedAuthFetch', () => ({ featureAuthFetch: vi.fn(), API_V1_BASE: '' }))
const fetchMock = vi.mocked(featureAuthFetch)
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
const noControls = { generated_at: '', items: [], may_change: false, configured_concurrency: 4 }
/** Answers the panel's own reading of its controls, and passes everything else to `answer`. */
const answerWith = (answer: () => Response) =>
  fetchMock.mockImplementation(async (path) => (path.endsWith('/controls') ? json(noControls) : answer()))
const posts = () => fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST')
beforeEach(() => { fetchMock.mockReset(); answerWith(() => json({})) })
afterEach(() => { cleanup(); vi.useRealTimers() })

const noop = () => undefined
const here = { position: { latitude: 19.1527, longitude: 77.3187, accuracy_metres: 12 } }
const there = { position: { latitude: 19.1517, longitude: 77.3167, accuracy_metres: 12 } }
const incidentList = (items = [incident()]) => ({ generated_at: '', total: items.length, items, unavailable_sources: [], scope_truncated: false })

describe('Manager Agent panel', () => {
  const show = (items = [incident()], onChanged = vi.fn(async () => undefined)) => {
    render(<ManagerAgentPanel incidents={incidentList(items)} briefing={null} overview={null} focusId={items[0].incident_id} onSelectCase={noop} onChanged={onChanged} />)
    return onChanged
  }
  it('needs a reason, then sends one request and shows the audit reference', async () => {
    answerWith(() => json({ operation: 'RETRY_JOB', target: 'j1', occurred_at: '', audit_reference: 'abcdef1234', message: 'Job queued again.', next_step_path: null }))
    const onChanged = show()
    fireEvent.click(screen.getByRole('button', { name: 'Retry the job' }))
    const dialog = screen.getByRole('dialog')
    const confirm = within(dialog).getByRole('button', { name: 'Retry the job' })
    expect(confirm).toBeDisabled()
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Worker restarted' } })
    fireEvent.click(confirm)
    await screen.findByText(/Job queued again. Audit reference abcdef12/)
    expect(posts()).toHaveLength(1)
    expect(JSON.parse(String(posts()[0][1]?.body))).toEqual({ operation: 'RETRY_JOB', reason: 'Worker restarted' })
    expect(onChanged).toHaveBeenCalled()
  })
  it('shows a refusal from the server as a failure', async () => {
    answerWith(() => json({ detail: 'Department administrator access required.' }, 403))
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

describe('escalation', () => {
  const show = (over: Parameters<typeof incident>[0]) =>
    render(<ManagerAgentPanel incidents={incidentList([incident({ status: 'ESCALATED', ...over })])} briefing={null} overview={null} focusId="i1" onSelectCase={noop} onChanged={vi.fn(async () => undefined)} />)
  const soon = new Date(Date.now() + 3_600_000).toISOString()
  const past = new Date(Date.now() - 3_600_000).toISOString()
  it('offers a second level only after the first review is overdue', () => {
    show({ escalation_level: 1, review_due_at: soon, assigned_reviewer_role: 'admin' })
    expect(screen.queryByRole('button', { name: 'Escalate' })).toBeNull()
    cleanup()
    show({ escalation_level: 1, review_due_at: past, assigned_reviewer_role: 'admin' })
    expect(screen.getByRole('button', { name: 'Escalate' })).toBeInTheDocument()
    cleanup()
    show({ escalation_level: 2, review_due_at: past, human_intervention_required: true })
    expect(screen.queryByRole('button', { name: 'Escalate' })).toBeNull()
    expect(screen.getByText(/A person must act now/)).toBeInTheDocument()
  })
  it('shows the recorded packet', async () => {
    answerWith(() => json({ operation: 'ESCALATE', target: '', occurred_at: '', audit_reference: null, message: 'Escalated.', next_step_path: null, escalation_packet: { policy_version: 'V4', blockers: ['No reply'], attempts: { messages: 2 } } }))
    show({ escalation_level: 1, review_due_at: past })
    fireEvent.click(screen.getByRole('button', { name: 'Escalate' }))
    const dialog = screen.getByRole('dialog')
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Still no reply' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Escalate' }))
    const packet = await screen.findByRole('region', { name: 'Escalation packet' })
    expect(within(packet).getByText('V4')).toBeInTheDocument()
    expect(within(packet).getByText('No reply')).toBeInTheDocument()
    expect(within(packet).getByText('Messages: 2')).toBeInTheDocument()
  })
})

describe('pauses and limits', () => {
  const active = { target: 'WHATSAPP', operation: 'PAUSE_CHANNEL', concurrency_limit: null, started_at: '', expires_at: '2026-12-01T10:00:00Z', reason: 'Token refused', audit_reference: null }
  it('is read-only for department staff', async () => {
    fetchMock.mockImplementation(async () => json({ ...noControls, items: [active] }))
    render(<ControlsPanel version="" />)
    await screen.findByText(/WhatsApp: paused until/)
    expect(screen.queryByRole('button')).toBeNull()
  })
  it('lets an administrator lower AI jobs below the configured number only', async () => {
    fetchMock.mockImplementation(async (_, init) => json(init?.method === 'POST' ? { message: 'ok', expires_at: null } : { ...noControls, may_change: true }))
    render(<ControlsPanel version="" />)
    fireEvent.change(await screen.findByLabelText('What to limit'), { target: { value: 'AI_JOBS' } })
    expect(within(screen.getByLabelText('Jobs at once')).getAllByRole('option').map((o) => o.textContent)).toEqual(['At most 1', 'At most 2', 'At most 3'])
    fireEvent.click(screen.getByRole('button', { name: 'Lower' }))
    const dialog = screen.getByRole('dialog')
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Provider is slow' } })
    fireEvent.click(within(dialog).getByRole('button', { name: /lower concurrency/i }))
    await screen.findByText(/It ends by itself/)
    expect(JSON.parse(String(posts()[0][1]?.body))).toEqual({ target: 'AI_JOBS', minutes: 60, operation: 'LOWER_CONCURRENCY', concurrency_limit: 1, reason: 'Provider is slow' })
  })
})

describe('AI employee change proposals', () => {
  const employee = { department_id: 'd1', department_name: 'Water', employee_name: 'Helper', model_provider: 'google_gemini', model_name: 'm1', instructions: 'Help.', tools: ['draft_email'], limits: { max_daily_runs: 200 }, draft_version: 1, published_revision: 1 }
  const proposal = { proposal_id: 'p1', department_id: 'd1', department_name: 'Water', status: 'PENDING', reason: 'Too many runs', differences: [{ field: 'max_daily_runs', before: '200', after: '50' }], previous_revision: 1, published_revision: null, proposed_at: '2026-12-01T00:00:00Z', decided_at: null, decision_note: null }
  const serve = (over: object) => fetchMock.mockImplementation(async (_, init) =>
    json(init?.method === 'POST' ? { ...proposal, status: 'APPROVED', published_revision: 2 } : { generated_at: '', items: [proposal], employees: [employee], may_propose: true, may_decide: false, ...over }))
  it('sends only what was changed, and gives a proposer no decision', async () => {
    serve({})
    render(<ConfigProposalsPanel />)
    await screen.findByText('Too many runs')
    expect(screen.queryByRole('button', { name: 'Approve and publish' })).toBeNull()
    fireEvent.change(screen.getByLabelText('AI employee'), { target: { value: 'd1' } })
    const send = screen.getByRole('button', { name: 'Send for approval' })
    fireEvent.change(screen.getByLabelText(/^Reason/), { target: { value: 'Fewer runs are enough' } })
    expect(send).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Max daily runs'), { target: { value: '80' } })
    fireEvent.click(send)
    await screen.findByText(/waiting for a platform administrator/)
    expect(JSON.parse(String(posts()[0][1]?.body))).toEqual({ department_id: 'd1', changes: { limits: { max_daily_runs: 80 } }, reason: 'Fewer runs are enough' })
  })
  it('lets a platform administrator approve with a reason', async () => {
    serve({ may_decide: true })
    render(<ConfigProposalsPanel />)
    fireEvent.click(await screen.findByRole('button', { name: 'Approve and publish' }))
    const dialog = screen.getByRole('dialog')
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Agreed' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve and publish' }))
    await screen.findByText(/Version 2 is live/)
    expect(posts()[0][0]).toContain('/config-proposals/p1/decision')
  })
  it('shows nothing to staff who may not propose', async () => {
    serve({ may_propose: false, items: [], employees: [] })
    const { container } = render(<ConfigProposalsPanel />)
    await waitFor(() => expect(container).toBeEmptyDOMElement())
  })
})

describe('usage and cost', () => {
  it('never shows a missing price as zero, and explains a refusal', async () => {
    const metrics = { generated_at: '', period_start: '2026-12-01T00:00:00Z', period_end: '2026-12-02T00:00:00Z', period_days: 30, metrics: [], unavailable_sources: [], scope_truncated: false }
    const line = { key: 'whatsapp:usd', label: 'WhatsApp cost', value: null, unit: 'usd', limit: null, note: '3 messages, 3 without a reported price.' }
    fetchMock.mockImplementation(async (path) => json(path.includes('/costs') ? { generated_at: '', period_start: '', period_days: 30, items: [line], unavailable_sources: [] } : metrics))
    render(<MetricsPanel />)
    await screen.findByText('No price reported')
    cleanup()
    fetchMock.mockImplementation(async (path) => (path.includes('/costs') ? json({ detail: 'no' }, 403) : json(metrics)))
    render(<MetricsPanel />)
    await screen.findByText(/only a platform administrator can see it/)
  })
})

describe('several cases and layers', () => {
  const base = { map: MAPS[0], crews: new Set<string>(), selectedId: null, motion: false, onMotionChange: noop, fullscreen: false, onToggleFullscreen: noop, onClearSelection: noop }
  const road = cityCase({ grievance_id: 'g2', tracking_ref: 'LS-SYNTH-2', category_name: 'Road Repair', area_label: 'Area Q', ...there })
  it('adds with Shift, starts from a button and hides one grievance type', () => {
    const onPick = vi.fn()
    const onGroup = vi.fn()
    render(<CivicCity {...base} cases={[cityCase(here), road]} onPick={onPick} onGroup={onGroup} />)
    fireEvent.keyDown(screen.getByRole('button', { name: /^LS-SYNTH-1/ }), { key: 'Enter', shiftKey: true })
    expect(onPick).toHaveBeenCalledWith({ kind: 'grievance', id: 'g1' }, true)
    fireEvent.click(screen.getByRole('button', { name: 'Select several' }))
    expect(onGroup).toHaveBeenCalledWith([])
    fireEvent.click(screen.getByRole('button', { name: 'Layers' }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Road segment' }))
    expect(screen.queryByRole('button', { name: /^LS-SYNTH-2/ })).toBeNull()
    expect(screen.getByRole('button', { name: /^LS-SYNTH-1/ })).toBeInTheDocument()
    expect(screen.getByText(/1 hidden by layers/)).toBeInTheDocument()
  })
  it('keeps every place when a filter hides other cases', () => {
    const all = [cityCase({ area_label: 'Area B', ...here }), road, cityCase({ ...here, grievance_id: 'g3', tracking_ref: 'LS-SYNTH-3', area_label: 'Area A' })]
    const where = () => screen.getByRole('button', { name: /^LS-SYNTH-2/ }).querySelector('circle')?.outerHTML
    const { rerender } = render(<CivicCity {...base} cases={all} all={all} onPick={noop} />)
    const before = where()
    rerender(<CivicCity {...base} cases={[road]} all={all} onPick={noop} />)
    expect(before).toBeTruthy()
    expect(where()).toBe(before)
  })
  it('shows the city alone until someone asks for the issues around it', () => {
    const beside = cityCase({ grievance_id: 'g9', tracking_ref: 'LS-SYNTH-9', position: { latitude: 19.16, longitude: 77.3187, accuracy_metres: 5 } })
    const onCityOnly = vi.fn()
    const cases = [cityCase(here), beside]
    const { rerender } = render(<CivicCity {...base} cases={cases} onPick={noop} cityOnly onCityOnly={onCityOnly} />)
    expect(screen.getAllByRole('button', { name: /^LS-SYNTH-/ })).toHaveLength(1)
    expect(screen.queryByText(/hidden by layers/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Show issues around (1)' }))
    expect(onCityOnly).toHaveBeenCalledWith(false)
    rerender(<CivicCity {...base} cases={cases} onPick={noop} cityOnly={false} onCityOnly={onCityOnly} />)
    expect(screen.getAllByRole('button', { name: /^LS-SYNTH-/ })).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Focus 3D city' })).toBeInTheDocument()
  })
  it('says one incident only for a confirmed link', () => {
    const pair = (id: string | null) => [cityCase({ ...here, shared_incident_id: id }), cityCase({ ...here, grievance_id: 'g2', tracking_ref: 'LS-SYNTH-2', shared_incident_id: id })]
    render(<CivicCity {...base} cases={pair(null)} onPick={noop} />)
    expect(screen.getByRole('button', { name: /^2 similar grievances, Water pipeline/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /confirmed incident/ })).toBeNull()
    cleanup()
    render(<CivicCity {...base} cases={pair('inc')} onPick={noop} />)
    expect(screen.getByRole('button', { name: /^One confirmed incident with 2/ })).toBeInTheDocument()
  })
  it('lists a group, also what arrives while it is open, and opens the one that is clicked', () => {
    const onPick = vi.fn()
    const water = (n: number) => cityCase({ ...here, grievance_id: `g${n}`, tracking_ref: `LS-SYNTH-${n}` })
    const { rerender } = render(<CivicCity {...base} cases={[water(1), water(3), road]} onPick={onPick} />)
    fireEvent.click(screen.getByRole('button', { name: /^2 similar grievances/ }))
    expect(onPick).not.toHaveBeenCalled()
    rerender(<CivicCity {...base} cases={[water(1), water(3), road, water(4)]} onPick={onPick} />)
    const list = within(screen.getByRole('dialog'))
    expect(list.getByText('3 similar grievances')).toBeInTheDocument()
    expect(list.queryByRole('button', { name: /LS-SYNTH-2/ })).toBeNull()
    fireEvent.click(list.getByRole('button', { name: /LS-SYNTH-4/ }))
    expect(onPick).toHaveBeenCalledWith({ kind: 'grievance', id: 'g4' }, false)
    expect(screen.queryByRole('dialog')).toBeNull()
  })
  it('keeps the list open while several are selected', () => {
    const onPick = vi.fn()
    render(<CivicCity {...base} group={[]} cases={[cityCase(here), cityCase({ ...here, grievance_id: 'g3', tracking_ref: 'LS-SYNTH-3' })]} onPick={onPick} />)
    fireEvent.click(screen.getByRole('button', { name: /^2 similar grievances/ }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: /LS-SYNTH-3/ }))
    expect(onPick).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
  it('compares a selection without offering a decision', () => {
    render(<GroupInspector cases={[cityCase(), road]} onOpen={noop} onRemove={noop} onClose={noop} />)
    expect(screen.getByText(/does not mean that they share a cause/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /approve|close case|assign/i })).toBeNull()
  })
})

describe('city without WebGL', () => {
  it('falls back to a working 2D map and labels positions as illustrative', () => {
    const onPick = vi.fn()
    render(<CivicCity map={MAPS[0]} cases={[cityCase(here)]} crews={new Set()} selectedId={null} motion={false} onMotionChange={noop} fullscreen={false} onToggleFullscreen={noop} onPick={onPick} onClearSelection={noop} />)
    fireEvent.keyDown(screen.getByRole('button', { name: /^LS-SYNTH-1/ }), { key: 'Enter' })
    expect(onPick).toHaveBeenCalledWith({ kind: 'grievance', id: 'g1' }, false)
    expect(screen.getByRole('button', { name: '3D view' })).toBeDisabled()
    expect(screen.getByText(/exact place that the citizen confirmed/)).toBeInTheDocument()
  })
})

describe('grievance inspector', () => {
  it('says when there is no location and never shows a live position', () => {
    render(<GrievanceInspector record={cityCase({ location_basis: 'unavailable', area_label: null, contractor: contractor() })} execution={null} executionError={null} incidents={[]} onOpenIncident={noop} onClose={noop} />)
    expect(screen.getByText('Not given, or hidden to protect the citizen')).toBeInTheDocument()
    expect(screen.getByText('Work in progress', { selector: 'dd' })).toBeInTheDocument()
    expect(screen.queryByText(/en route/i)).toBeNull()
  })
})

describe('cases without a pin', () => {
  it('lists every one with its reason and leaves none out', () => {
    const cases = [
      cityCase(here), cityCase({ grievance_id: 'g2', position: { latitude: 19.11157, longitude: 77.29307, accuracy_metres: null } }),
      cityCase({ grievance_id: 'g3', position: { latitude: 19.3, longitude: 77.3, accuracy_metres: null } }), cityCase({ grievance_id: 'g4' }), cityCase({ grievance_id: 'g5', area_label: null, location_basis: 'unavailable' }),
    ]
    render(<ElsewherePanel cases={cases} map={MAPS[0]} onSelect={noop} />)
    expect(screen.getByRole('region', { name: 'Not on this map (4)' })).toBeInTheDocument()
    for (const text of [/^On another map: SGGS.*\(1\)$/, 'Exact place is outside every map (1)', 'Only an area name was given (1)', 'Place not given or hidden (1)']) expect(screen.getByText(text)).toBeInTheDocument()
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
