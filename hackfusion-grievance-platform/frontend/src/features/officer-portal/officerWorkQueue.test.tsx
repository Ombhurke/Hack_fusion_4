import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import axe from 'axe-core'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { setAuthClientForTests } from '../../services/authService'
import type { OfficerWorkQueueResponse } from '../../types/officer'
import { OfficerWorkQueuePage } from './OfficerWorkQueuePage'

function createDeferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

async function flushFakeAsync(steps = 6) {
  for (let i = 0; i < steps; i += 1) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5)
      await Promise.resolve()
    })
  }
}

function mockSignedInOfficer() {
  setAuthClientForTests({
    signInWithOtp: vi.fn().mockResolvedValue({ data: { user: null, session: null }, error: null }),
    getSession: vi.fn().mockResolvedValue({
      data: {
        session: {
          access_token: 'mock-officer-token',
          user: {
            id: '00000000-0000-4000-8000-000000000201',
            email: 'officer.water@example.gov.in',
          },
        },
      },
      error: null,
    }),
    signOut: vi.fn().mockResolvedValue({ error: null }),
    onAuthStateChange: vi.fn().mockReturnValue({
      data: { subscription: { unsubscribe: vi.fn() } },
    }),
    exchangeCodeForSession: vi.fn().mockResolvedValue({ data: { session: null }, error: null }),
    verifyOtp: vi.fn().mockResolvedValue({ data: { session: null }, error: null }),
  })
}

function sampleQueueResponse(
  overrides: Partial<OfficerWorkQueueResponse> = {},
): OfficerWorkQueueResponse {
  return {
    actor_user_id: '00000000-0000-4000-8000-000000000201',
    staff_roles: ['officer'],
    permitted_departments: [
      {
        department_id: '00000000-0000-4000-8000-00000000d001',
        department_code: 'D002',
        department_name: 'Water Supply Department',
        role: 'officer',
        jurisdiction_id: '00000000-0000-4000-8000-00000000a001',
        jurisdiction_name: 'Nanded',
      },
    ],
    total_count: 25,
    limit: 20,
    offset: 0,
    has_more: true,
    applied_filters: {
      department_id: null,
      status: null,
      category: null,
      subcategory: null,
      jurisdiction_id: null,
      assigned_officer_id: null,
      unassigned: false,
      assigned_scope: 'all',
      priority: null,
      date_from: null,
      date_to: null,
      search: null,
      sort: 'newest',
    },
    filter_options: {
      statuses: ['SUBMITTED', 'ASSIGNED', 'IN_PROGRESS', 'RESOLVED'],
      priorities: ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'],
      departments: [
        {
          department_id: '00000000-0000-4000-8000-00000000d001',
          department_code: 'D002',
          department_name: 'Water Supply Department',
          role: 'officer',
          jurisdiction_id: '00000000-0000-4000-8000-00000000a001',
          jurisdiction_name: 'Nanded',
        },
      ],
      categories: [
        {
          category_id: 'C003',
          category_name: 'Water Supply',
          subcategory: 'Pipeline leakage',
          responsible_department_id: '00000000-0000-4000-8000-00000000d001',
          responsible_department_code: 'D002',
          responsible_department_name: 'Water Supply Department',
          sla_days: 3,
          default_priority: 'HIGH',
          sensitive: false,
          identity_hiding: false,
        },
      ],
      jurisdictions: [
        {
          id: '00000000-0000-4000-8000-00000000a001',
          jurisdiction_code: 'TALUKA-NANDED',
          name: 'Nanded',
          jurisdiction_level: 'TALUKA',
        },
      ],
    },
    items: [
      {
        id: '00000000-0000-4000-8000-000000009001',
        tracking_ref: 'LS-2026-W001',
        title: 'Burst main pipeline near Ward 7',
        public_summary: 'Ward 7 main supply valve ruptured since 6 AM.',
        category_id: 'C003',
        category_name: 'Water Supply',
        subcategory: 'Pipeline leakage',
        department_id: '00000000-0000-4000-8000-00000000d001',
        department_name: 'Water Supply Department',
        jurisdiction_id: '00000000-0000-4000-8000-00000000a001',
        taluka_name: 'Nanded',
        locality: 'Shivaji Nagar',
        canonical_status: 'ASSIGNED',
        status_label: 'Assigned',
        priority: 'HIGH',
        sla_due_at: '2026-12-02T10:00:00Z',
        assigned_officer_id: '00000000-0000-4000-8000-000000000201',
        is_assigned_to_me: true,
        is_sensitive: false,
        created_at: '2026-11-28T10:00:00Z',
        updated_at: '2026-11-29T10:00:00Z',
      },
    ],
    ...overrides,
  }
}

describe('LokSuno O7 Department Work Queue UI', () => {
  afterEach(() => {
    vi.useRealTimers()
    cleanup()
    window.localStorage.clear()
    window.sessionStorage.clear()
    setAuthClientForTests(null)
    vi.restoreAllMocks()
  })

  it('denies unauthorized accounts cleanly without showing fabricated cases', async () => {
    mockSignedInOfficer()
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: 'Active officer assignment required.' }), {
        status: 403,
      }),
    )

    render(<OfficerWorkQueuePage />)

    await waitFor(() => {
      expect(
        screen.getByRole('heading', { name: 'Department queue access restricted' }),
      ).toBeInTheDocument()
    })
    expect(screen.queryByText(/LS-2026-/)).not.toBeInTheDocument()
  })

  it('filters, searches, sorts, paginates, opens case preview, and passes axe audit', async () => {
    mockSignedInOfficer()

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/staff')) {
        return new Response(JSON.stringify({ staff: [] }), { status: 200 })
      }
      if (url.includes('/transitions')) {
        return new Response(
          JSON.stringify({
            current_status: 'ASSIGNED',
            current_label: 'Assigned',
            version: 1,
            allowed_transitions: [],
          }),
          { status: 200 },
        )
      }
      if (url.includes('/sla')) {
        return new Response(JSON.stringify({}), { status: 404 })
      }
      if (url.includes('/notes')) {
        return new Response(JSON.stringify({ notes: [] }), { status: 200 })
      }
      if (url.includes('/assignment')) {
        return new Response(JSON.stringify({ items: [] }), { status: 200 })
      }
      if (url.includes('offset=20')) {
        return new Response(
          JSON.stringify(
            sampleQueueResponse({
              offset: 20,
              has_more: false,
              items: [
                {
                  ...sampleQueueResponse().items[0],
                  id: '00000000-0000-4000-8000-000000009021',
                  tracking_ref: 'LS-2026-W021',
                  title: 'Page 2 leakage report',
                },
              ],
            }),
          ),
          { status: 200 },
        )
      }
      return new Response(JSON.stringify(sampleQueueResponse()), { status: 200 })
    })

    const { container } = render(<OfficerWorkQueuePage />)

    await waitFor(() => {
      expect(screen.getByText('Burst main pipeline near Ward 7')).toBeInTheDocument()
    })
    expect(screen.getByText('LS-2026-W001')).toBeInTheDocument()
    expect(screen.getByText('Assigned to you')).toBeInTheDocument()
    expect(screen.getByText('Showing 1–1 of 25 cases')).toBeInTheDocument()

    // Open Filters popover, apply status/sort, search, and paginate
    fireEvent.click(screen.getByRole('button', { name: /Filters/ }))
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'ASSIGNED' } })
    fireEvent.change(screen.getByLabelText('Sort order'), { target: { value: 'oldest' } })
    fireEvent.change(screen.getByLabelText('Search cases'), { target: { value: 'Ward 7' } })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))

    await waitFor(() => {
      const calls = fetchSpy.mock.calls.map(([u]) => String(u))
      expect(calls.some((u) => u.includes('status=ASSIGNED') && u.includes('search=Ward+7'))).toBe(
        true,
      )
    })

    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await waitFor(() => {
      expect(screen.getByText('LS-2026-W021')).toBeInTheDocument()
    })

    // Open integrated case workspace cleanly with six focused tabs
    fireEvent.click(screen.getByRole('button', { name: 'Open case' }))
    expect(
      screen.getByRole('region', { name: 'Authorized queue case summary' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Overview' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Communication' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Evidence & Verification' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Work Orders' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Activity Timeline' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Final Review' })).toBeInTheDocument()

    const results = await axe.run(container, {
      rules: { 'color-contrast': { enabled: false } },
    })
    expect(results.violations).toEqual([])
  })

  it('handles empty queue and error retry recovery cleanly', async () => {
    mockSignedInOfficer()

    let attempt = 0
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => {
      attempt += 1
      if (attempt === 1) {
        return new Response(JSON.stringify({ detail: 'Queue database timeout' }), { status: 503 })
      }
      return new Response(
        JSON.stringify(sampleQueueResponse({ total_count: 0, has_more: false, items: [] })),
        { status: 200 },
      )
    })

    render(<OfficerWorkQueuePage />)

    await waitFor(() => {
      expect(screen.getByText('Queue database timeout')).toBeInTheDocument()
    })
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    await waitFor(() => {
      expect(
        screen.getByText('No matching cases in your department queue'),
      ).toBeInTheDocument()
    })
  })

  it('clears the direct-case loading banner when the queue resolves an existing ?trackingRef= case', async () => {
    mockSignedInOfficer()
    window.history.replaceState({}, '', '/officer/grievances?trackingRef=LS-2026-00042')

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/staff')) {
        return new Response(JSON.stringify({ staff: [] }), { status: 200 })
      }
      if (url.includes('/api/v1/officer/grievances/LS-2026-00042')) {
        // Keep direct fetch slightly slower so the queue resolves first
        await new Promise((resolve) => setTimeout(resolve, 60))
        return new Response(
          JSON.stringify(
            sampleQueueResponse().items[0],
          ),
          { status: 200 },
        )
      }
      if (url.includes('/api/v1/officer/grievances')) {
        return new Response(JSON.stringify(sampleQueueResponse()), { status: 200 })
      }
      return new Response(JSON.stringify({ detail: 'Not found' }), { status: 404 })
    })

    render(<OfficerWorkQueuePage initialTrackingRef="LS-2026-00042" />)

    await waitFor(() => {
      expect(
        screen.getByRole('heading', { name: 'Burst main pipeline near Ward 7' }),
      ).toBeInTheDocument()
    })
    expect(screen.queryByText('Loading requested grievance case')).not.toBeInTheDocument()
  })

  it('shows only the list or only the case, and never reopens an old case by itself', async () => {
    window.history.replaceState({}, '', '/officer/grievances')
    mockSignedInOfficer()
    const complaint = `The pipe is leaking. ${'Water is wasted all day. '.repeat(20)}`
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input)
      if (/\/officer\/grievances(\?|$)/.test(url)) {
        const base = sampleQueueResponse()
        return new Response(JSON.stringify({ ...base, items: [{ ...base.items[0], public_summary: complaint }] }), { status: 200 })
      }
      return new Response(JSON.stringify({ detail: 'Not found' }), { status: 404 })
    })
    const view = render(<OfficerWorkQueuePage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Open case' }))
    expect(screen.queryByRole('table')).toBeNull()
    expect(window.location.pathname).toMatch(/^\/officer\/grievances\/LS-/)

    const more = screen.getByRole('button', { name: 'Show the full complaint' })
    expect(more).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(more)
    expect(screen.getByRole('button', { name: 'Show less' })).toHaveAttribute('aria-expanded', 'true')

    fireEvent.click(screen.getByRole('button', { name: 'Back to grievances' }))
    expect(await screen.findByRole('table')).toBeInTheDocument()
    expect(window.location.pathname).toBe('/officer/grievances')

    // A case that was open in an earlier visit stays closed on the list address.
    fireEvent.click(screen.getByRole('button', { name: 'Open case' }))
    view.unmount()
    window.history.replaceState({}, '', '/officer/grievances')
    render(<OfficerWorkQueuePage />)
    expect(await screen.findByRole('table')).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: 'Overview' })).toBeNull()
  })

  it('distinguishes HTTP 500 from unreachable server and clears stale search rows', async () => {
    window.history.replaceState({}, '', '/officer/grievances')
    mockSignedInOfficer()
    let mode: 'ok' | 'http500' | 'offline' = 'ok'

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/staff')) {
        return new Response(JSON.stringify({ staff: [] }), { status: 200 })
      }
      if (mode === 'http500') {
        return new Response('Internal Server Error', { status: 500 })
      }
      if (mode === 'offline') {
        throw new TypeError('Failed to fetch')
      }
      return new Response(JSON.stringify(sampleQueueResponse()), { status: 200 })
    })

    render(<OfficerWorkQueuePage />)

    await waitFor(() => {
      expect(screen.getByText('LS-2026-W001')).toBeInTheDocument()
    })

    // Search triggers HTTP 500 -> stale row MUST disappear and title shows Server error (HTTP 500)
    mode = 'http500'
    fireEvent.change(screen.getByLabelText('Search cases'), { target: { value: 'LS-2026-248C9703' } })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))

    await waitFor(() => {
      expect(screen.getByText('Server error (HTTP 500)')).toBeInTheDocument()
    })
    expect(screen.getByText(/internal error \(HTTP 500\)/i)).toBeInTheDocument()
    expect(screen.queryByText('LS-2026-W001')).not.toBeInTheDocument()
    expect(screen.queryByText('No matching cases in your department queue')).not.toBeInTheDocument()

    // Retry while API unreachable -> distinct "Server unreachable" error, zero stale rows
    mode = 'offline'
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    await waitFor(() => {
      expect(screen.getByText('Server unreachable')).toBeInTheDocument()
    })
    expect(screen.queryByText('LS-2026-W001')).not.toBeInTheDocument()
  })

  it('settles a foreground zero-result search cleanly across polling ticks without hanging', async () => {
    vi.useFakeTimers()
    window.history.replaceState({}, '', '/officer/grievances')
    mockSignedInOfficer()

    const pendingZeroSearch = createDeferred<Response>()
    let searchRequests = 0

    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('search=LS-2026-OUTSCOPE')) {
        searchRequests += 1
        return pendingZeroSearch.promise
      }
      return Promise.resolve(new Response(JSON.stringify(sampleQueueResponse()), { status: 200 }))
    })

    render(<OfficerWorkQueuePage />)

    await flushFakeAsync()
    expect(screen.getByText('LS-2026-W001')).toBeInTheDocument()

    // Submit a slow search returning zero matches; stale row clears immediately.
    fireEvent.change(screen.getByLabelText('Search cases'), {
      target: { value: 'LS-2026-OUTSCOPE' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))

    await flushFakeAsync()
    expect(screen.getByText('Loading department work queue...')).toBeInTheDocument()
    expect(screen.queryByText('LS-2026-W001')).not.toBeInTheDocument()

    // Advance past two 10s polling ticks and fire visibilitychange while foreground is pending.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(25000)
      document.dispatchEvent(new Event('visibilitychange'))
    })
    await flushFakeAsync()
    expect(searchRequests).toBe(1)
    expect(screen.getByText('Loading department work queue...')).toBeInTheDocument()

    // Resolve the foreground search with zero matches -> loading clears cleanly.
    pendingZeroSearch.resolve(
      new Response(
        JSON.stringify(sampleQueueResponse({ total_count: 0, has_more: false, items: [] })),
        { status: 200 },
      ),
    )
    await flushFakeAsync()

    expect(screen.queryByText('Loading department work queue...')).not.toBeInTheDocument()
    expect(
      screen.getByText('No matching cases in your department queue'),
    ).toBeInTheDocument()
    expect(screen.queryByText('LS-2026-W001')).not.toBeInTheDocument()
  })

  it('aborts and ignores superseded rapid search responses so latest filter wins', async () => {
    vi.useFakeTimers()
    window.history.replaceState({}, '', '/officer/grievances')
    mockSignedInOfficer()

    const firstSearch = createDeferred<Response>()
    const secondSearch = createDeferred<Response>()
    let firstSignal: AbortSignal | undefined

    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('search=FIRST')) {
        firstSignal = init?.signal ?? undefined
        return firstSearch.promise
      }
      if (url.includes('search=SECOND')) {
        return secondSearch.promise
      }
      return Promise.resolve(new Response(JSON.stringify(sampleQueueResponse()), { status: 200 }))
    })

    render(<OfficerWorkQueuePage />)
    await flushFakeAsync()
    expect(screen.getByText('LS-2026-W001')).toBeInTheDocument()

    // Trigger FIRST search
    fireEvent.change(screen.getByLabelText('Search cases'), { target: { value: 'FIRST' } })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))
    await flushFakeAsync()

    // Rapidly replace with SECOND search
    fireEvent.change(screen.getByLabelText('Search cases'), { target: { value: 'SECOND' } })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))
    await flushFakeAsync()
    expect(firstSignal?.aborted).toBe(true)

    // SECOND completes first with LS-2026-NEW2
    secondSearch.resolve(
      new Response(
        JSON.stringify(
          sampleQueueResponse({
            total_count: 1,
            has_more: false,
            items: [
              {
                ...sampleQueueResponse().items[0],
                id: '00000000-0000-4000-8000-000000009099',
                tracking_ref: 'LS-2026-NEW2',
                title: 'Latest matching case',
              },
            ],
          }),
        ),
        { status: 200 },
      ),
    )
    await flushFakeAsync()
    expect(screen.getByText('LS-2026-NEW2')).toBeInTheDocument()
    expect(screen.queryByText('Loading department work queue...')).not.toBeInTheDocument()

    // Late resolution of FIRST must be ignored completely (even if mock ignored AbortSignal)
    firstSearch.resolve(
      new Response(
        JSON.stringify(
          sampleQueueResponse({
            total_count: 1,
            has_more: false,
            items: [
              {
                ...sampleQueueResponse().items[0],
                id: '00000000-0000-4000-8000-000000009088',
                tracking_ref: 'LS-2026-STALE1',
                title: 'Stale superseded case',
              },
            ],
          }),
        ),
        { status: 200 },
      ),
    )
    await flushFakeAsync()
    expect(screen.getByText('LS-2026-NEW2')).toBeInTheDocument()
    expect(screen.queryByText('LS-2026-STALE1')).not.toBeInTheDocument()
  })

  it('prevents a slow stale background poll from overwriting a foreground empty result', async () => {
    vi.useFakeTimers()
    window.history.replaceState({}, '', '/officer/grievances')
    mockSignedInOfficer()

    const slowPoll = createDeferred<Response>()
    let pollStarted = false
    let pollSignal: AbortSignal | undefined
    let queueCalls = 0

    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('search=NONE')) {
        return Promise.resolve(
          new Response(
            JSON.stringify(sampleQueueResponse({ total_count: 0, has_more: false, items: [] })),
            { status: 200 },
          ),
        )
      }
      queueCalls += 1
      if (queueCalls === 2) {
        pollStarted = true
        pollSignal = init?.signal ?? undefined
        return slowPoll.promise
      }
      return Promise.resolve(new Response(JSON.stringify(sampleQueueResponse()), { status: 200 }))
    })

    render(<OfficerWorkQueuePage />)
    await flushFakeAsync()
    expect(screen.getByText('LS-2026-W001')).toBeInTheDocument()

    // Trigger one 10s poll and hold it open
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10010)
    })
    await flushFakeAsync()
    expect(pollStarted).toBe(true)

    // Foreground search runs while the poll is still in-flight -> poll aborted, empty result shown
    fireEvent.change(screen.getByLabelText('Search cases'), { target: { value: 'NONE' } })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))
    await flushFakeAsync()
    expect(pollSignal?.aborted).toBe(true)
    expect(screen.getByText('No matching cases in your department queue')).toBeInTheDocument()

    // Late poll response resolves with old row -> must NOT overwrite the empty search result
    slowPoll.resolve(new Response(JSON.stringify(sampleQueueResponse()), { status: 200 }))
    await flushFakeAsync()
    expect(screen.getByText('No matching cases in your department queue')).toBeInTheDocument()
    expect(screen.queryByText('LS-2026-W001')).not.toBeInTheDocument()
  })

  it('revokes queue and open case detail when silent polling receives 401/403', async () => {
    vi.useFakeTimers()
    window.history.replaceState({}, '', '/officer/grievances')
    mockSignedInOfficer()

    let revokePolling = false
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (
        url.includes('/staff') ||
        url.includes('/notes') ||
        url.includes('/assignment') ||
        url.includes('/transitions')
      ) {
        return Promise.resolve(new Response(JSON.stringify({ items: [], notes: [], staff: [], allowed_transitions: [] }), { status: 200 }))
      }
      if (url.includes('/sla')) {
        return Promise.resolve(new Response(JSON.stringify({}), { status: 404 }))
      }
      if (revokePolling && url.includes('/api/v1/officer/grievances')) {
        return Promise.resolve(
          new Response(JSON.stringify({ detail: 'Assignment revoked.' }), { status: 403 }),
        )
      }
      return Promise.resolve(new Response(JSON.stringify(sampleQueueResponse()), { status: 200 }))
    })

    render(<OfficerWorkQueuePage />)
    await flushFakeAsync()
    expect(screen.getByText('LS-2026-W001')).toBeInTheDocument()

    // Open a case detail pane
    fireEvent.click(screen.getByRole('button', { name: 'Open case' }))
    await flushFakeAsync()
    expect(screen.getByRole('region', { name: 'Authorized queue case summary' })).toBeInTheDocument()

    // Next poll returns 403 -> queue AND open case detail must be cleared cleanly
    revokePolling = true
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10010)
    })
    await flushFakeAsync()
    expect(
      screen.getByRole('heading', { name: 'Department queue access restricted' }),
    ).toBeInTheDocument()
    expect(screen.queryByText('LS-2026-W001')).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Authorized queue case summary' })).not.toBeInTheDocument()
    expect(screen.queryByText('Loading department work queue...')).not.toBeInTheDocument()
  })

  it('settles foreground loading cleanly on request timeout or abort-free failure', async () => {
    vi.useFakeTimers()
    window.history.replaceState({}, '', '/officer/grievances')
    mockSignedInOfficer()

    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('search=TIMEOUT')) {
        return Promise.resolve(
          new Response(JSON.stringify({ detail: 'Gateway timeout while searching queue.' }), {
            status: 504,
          }),
        )
      }
      return Promise.resolve(new Response(JSON.stringify(sampleQueueResponse()), { status: 200 }))
    })

    render(<OfficerWorkQueuePage />)
    await flushFakeAsync()
    expect(screen.getByText('LS-2026-W001')).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('Search cases'), { target: { value: 'TIMEOUT' } })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))
    await flushFakeAsync()

    expect(screen.queryByText('Loading department work queue...')).not.toBeInTheDocument()
    expect(screen.getByText('Server error (HTTP 504)')).toBeInTheDocument()
    expect(screen.getByText('Gateway timeout while searching queue.')).toBeInTheDocument()
    expect(screen.queryByText('LS-2026-W001')).not.toBeInTheDocument()
  })
})
