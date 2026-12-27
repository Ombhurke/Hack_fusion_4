import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CitizenSupportCompanion } from './CitizenSupportCompanion'
import { SESSION_STORAGE_KEY } from './supportCompanionTypes'
import type {
  GrievanceDraftSummary,
  SupportMessageResponse,
  SupportSessionResponse,
} from './supportTypes'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function makeSummary(
  id: string,
  label: string,
  version: number,
  opts?: Partial<GrievanceDraftSummary>,
): GrievanceDraftSummary {
  return {
    draft_id: id,
    label,
    stage: 'gathering_info',
    lifecycle_stage: 'gathering_info',
    version,
    category_name: label,
    department_name: 'Municipal Dept',
    taluka_name: '',
    locality: '',
    location_source: 'unset',
    location_confirmed: false,
    evidence_status: 'not_decided',
    attachment_count: 0,
    is_active: true,
    submission_ref: null,
    ...opts,
  }
}

function makeMsgResp(
  sid: string,
  overrides: Partial<SupportMessageResponse>,
): SupportMessageResponse {
  return {
    message_id: `msg-${Math.random().toString(36).slice(2, 8)}`,
    session_id: sid,
    intent: 'support.submission_guidance',
    confidence_band: 'high',
    clarification_needed: true,
    reply: 'OK',
    language: 'en',
    citations: [],
    suggested_actions: [],
    tool_executions: [],
    emergency_bypass_triggered: false,
    handoff_recommended: false,
    fallback_used: false,
    trace_id: 'tr-test',
    ...overrides,
  }
}

describe('CitizenSupportCompanion authoritative draft & location reconciliation', () => {
  beforeEach(() => {
    window.sessionStorage.clear()
    window.localStorage.clear()
    vi.restoreAllMocks()
  })

  afterEach(() => {
    cleanup()
    vi.unstubAllGlobals()
  })

  it('reconciles draft_version after GPS dismissal and respects explicit manual override + separate drafts', async () => {
    const sid = 'aaaaaaaa-1111-2222-3333-444444444444'
    const geoCalls = { count: 0 }
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        getCurrentPosition: (_ok: PositionCallback, err: PositionErrorCallback) => {
          geoCalls.count += 1
          err({ code: 1, message: 'User denied Geolocation' } as GeolocationPositionError)
        },
      },
    })

    const posted: Array<Record<string, unknown>> = []
    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.endsWith('/api/v1/ai/support/sessions') && init?.method === 'POST') {
          return jsonResponse({
            session_id: sid,
            owner_type: 'authenticated',
            preferred_language: 'en',
            expires_at: '2026-12-28T00:00:00Z',
          })
        }
        if (url.includes(`/sessions/${sid}/messages`) && init?.method === 'POST') {
          const body = JSON.parse(String(init.body)) as Record<string, unknown>
          posted.push(body)
          if (posted.length === 1) {
            return jsonResponse(
              makeMsgResp(sid, {
                reply: 'I cannot order headphones, but I started a streetlight draft. Checking location.',
                client_action: 'request_live_location',
                active_draft_id: 'drf_light',
                draft_version: 1,
                draft_summaries: [makeSummary('drf_light', 'Streetlights', 1)],
              }),
            )
          }
          if (posted.length === 2) {
            // Automatic GPS denial follow-up bumps draft version to 2
            return jsonResponse(
              makeMsgResp(sid, {
                reply: 'Location access was unavailable. Please enter Taluka and landmark manually.',
                client_action: 'none',
                active_draft_id: 'drf_light',
                draft_version: 2,
                draft_summaries: [makeSummary('drf_light', 'Streetlights', 2)],
              }),
            )
          }
          // Turn 3 must receive expected_draft_version=2 and gps_available=false + no saved address!
          return jsonResponse(
            makeMsgResp(sid, {
              reply: 'Saved streetlights draft with manual location and started a separate sanitation draft.',
              client_action: 'request_live_location', // must NOT re-prompt after explicit decline!
              active_draft_id: 'drf_garbage',
              draft_version: 1,
              draft_summaries: [
                makeSummary('drf_light', 'Streetlights', 3, {
                  is_active: false,
                  lifecycle_stage: 'suspended',
                  taluka_name: 'Nagpur Urban',
                  locality: 'Near Dharampeth library',
                  location_source: 'current_turn_text',
                  location_confirmed: true,
                }),
                makeSummary('drf_garbage', 'Garbage collection', 1, {
                  is_active: true,
                  taluka_name: 'Nagpur Urban',
                  locality: 'Laxmi Nagar square',
                  location_source: 'current_turn_text',
                  location_confirmed: true,
                }),
              ],
            }),
          )
        }
        return jsonResponse({})
      }),
    )

    render(<CitizenSupportCompanion variant="inline" authToken="jwt-test" userId="u-1" />)

    const box = screen.getByRole('textbox')
    fireEvent.change(box, {
      target: {
        value:
          'Order two headphones. Also draft a grievance about streetlights not working near Dharampeth.',
      },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))

    await waitFor(() => {
      expect(screen.getByText(/Location access was unavailable/i)).toBeTruthy()
    })
    expect(posted.length).toBe(2)
    expect(posted[1].target_draft_id).toBe('drf_light')
    expect(posted[1].expected_draft_version).toBe(1)
    expect(geoCalls.count).toBe(1)

    fireEvent.change(screen.getByRole('textbox'), {
      target: {
        value:
          'Do not use GPS or my saved address. Location is Nagpur Urban, near Dharampeth library. Also start a separate grievance for garbage near Laxmi Nagar square.',
      },
    })
    await waitFor(() => {
      expect((screen.getByRole('button', { name: 'Send' }) as HTMLButtonElement).disabled).toBe(false)
    })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))

    await waitFor(() => {
      expect(posted.length).toBe(3)
    })
    expect(posted[2].target_draft_id).toBe('drf_light')
    expect(posted[2].expected_draft_version).toBe(2)
    const ctx3 = posted[2].client_context as Record<string, unknown>
    expect(ctx3.gps_available).toBe(false)
    expect(ctx3.saved_locality).toBeNull()
    expect(ctx3.saved_taluka_name).toBeNull()

    // Wait for assistant reply & confirm NO second automatic browser permission prompt fired
    await waitFor(() => {
      expect(screen.getByText(/started a separate sanitation draft/i)).toBeTruthy()
    })
    expect(geoCalls.count).toBe(1)
  })

  it('reconciles draft_version after GPS allowed follow-up so subsequent turn sends the new version', async () => {
    const sid = 'bbbbbbbb-1111-2222-3333-444444444444'
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        getCurrentPosition: (ok: PositionCallback) => {
          ok({
            coords: { latitude: 21.1458, longitude: 79.0882, accuracy: 15 },
          } as GeolocationPosition)
        },
      },
    })

    const posted: Array<Record<string, unknown>> = []
    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('nominatim') || url.includes('reverse')) {
          return jsonResponse({ display_name: 'Sitabuldi, Nagpur Urban, Maharashtra' })
        }
        if (url.endsWith('/api/v1/ai/support/sessions') && init?.method === 'POST') {
          return jsonResponse({
            session_id: sid,
            owner_type: 'authenticated',
            preferred_language: 'en',
            expires_at: '2026-12-28T00:00:00Z',
          })
        }
        if (url.includes(`/sessions/${sid}/messages`) && init?.method === 'POST') {
          const body = JSON.parse(String(init.body)) as Record<string, unknown>
          posted.push(body)
          if (posted.length === 1) {
            return jsonResponse(
              makeMsgResp(sid, {
                reply: 'Checking live location for water issue.',
                client_action: 'request_live_location',
                active_draft_id: 'drf_water',
                draft_version: 1,
                draft_summaries: [makeSummary('drf_water', 'Water supply', 1)],
              }),
            )
          }
          if (posted.length === 2) {
            return jsonResponse(
              makeMsgResp(sid, {
                reply: 'Recorded your GPS location.',
                client_action: 'none',
                active_draft_id: 'drf_water',
                draft_version: 2,
                draft_summaries: [makeSummary('drf_water', 'Water supply', 2)],
              }),
            )
          }
          return jsonResponse(
            makeMsgResp(sid, {
              reply: 'Updated timing.',
              client_action: 'none',
              active_draft_id: 'drf_water',
              draft_version: 3,
              draft_summaries: [makeSummary('drf_water', 'Water supply', 3)],
            }),
          )
        }
        return jsonResponse({})
      }),
    )

    render(<CitizenSupportCompanion variant="inline" authToken="jwt-test" userId="u-2" />)
    const box = screen.getByRole('textbox')
    fireEvent.change(box, { target: { value: 'No water supply since yesterday.' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))

    await waitFor(() => {
      expect(screen.getByText(/Recorded your GPS location/i)).toBeTruthy()
    })
    expect(posted.length).toBe(2)
    expect(posted[1].target_draft_id).toBe('drf_water')
    expect(posted[1].expected_draft_version).toBe(1)

    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'It started at 6 AM.' } })
    await waitFor(() => {
      expect((screen.getByRole('button', { name: 'Send' }) as HTMLButtonElement).disabled).toBe(false)
    })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))

    await waitFor(() => {
      expect(posted.length).toBe(3)
    })
    expect(posted[2].target_draft_id).toBe('drf_water')
    expect(posted[2].expected_draft_version).toBe(2)
  })

  it('shows stale_ignored conflict feedback, refreshes authoritative state, and retries without duplicating user turn', async () => {
    const sid = 'cccccccc-1111-2222-3333-444444444444'
    window.sessionStorage.setItem(
      SESSION_STORAGE_KEY,
      JSON.stringify({ sessionId: sid, anonToken: null }),
    )
    const posted: Array<Record<string, unknown>> = []
    let resumeCount = 0

    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.endsWith(`/sessions/${sid}`) && (!init?.method || init.method === 'GET')) {
          resumeCount += 1
          const ver = resumeCount === 1 ? 2 : 5
          const sess: SupportSessionResponse = {
            session_id: sid,
            owner_type: 'authenticated',
            preferred_language: 'en',
            expires_at: '2026-12-28T00:00:00Z',
            active_draft_id: 'drf_1',
            draft_version: ver,
            draft_summaries: [makeSummary('drf_1', 'Drainage', ver)],
            messages: [],
          }
          return jsonResponse(sess)
        }
        if (url.includes(`/sessions/${sid}/messages`) && init?.method === 'POST') {
          const body = JSON.parse(String(init.body)) as Record<string, unknown>
          posted.push(body)
          if (posted.length === 1) {
            return jsonResponse(
              makeMsgResp(sid, {
                reply:
                  'Your draft was updated in a newer turn, so I ignored an older out-of-order response to protect your latest changes.',
                stale_ignored: true,
                active_draft_id: 'drf_1',
                draft_version: 5,
                draft_summaries: [makeSummary('drf_1', 'Drainage', 5)],
              }),
            )
          }
          return jsonResponse(
            makeMsgResp(sid, {
              reply: 'Saved your update on the latest version.',
              stale_ignored: false,
              active_draft_id: 'drf_1',
              draft_version: 6,
              draft_summaries: [makeSummary('drf_1', 'Drainage', 6)],
            }),
          )
        }
        return jsonResponse({})
      }),
    )

    render(<CitizenSupportCompanion variant="inline" authToken="jwt-test" userId="u-3" />)
    await waitFor(() => expect(resumeCount).toBe(1))

    const box = screen.getByRole('textbox')
    fireEvent.change(box, { target: { value: 'Overflow near ward 5 park.' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))

    await waitFor(() => {
      expect(screen.getByText(/older out-of-order response/i)).toBeTruthy()
    })
    expect(resumeCount).toBe(2)

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    await waitFor(() => {
      expect(screen.getByText(/Saved your update on the latest version/i)).toBeTruthy()
    })
    expect(posted[1].expected_draft_version).toBe(5)
    // Clicking Retry must NOT append a duplicate citizen message bubble!
    expect(screen.getAllByText('Overflow near ward 5 park.')).toHaveLength(1)
  })

  it('fences pending GPS follow-up when user switches/starts a new draft before geolocation resolves', async () => {
    const sid = 'dddddddd-1111-2222-3333-444444444444'
    let resolveGeo: ((pos: GeolocationPosition) => void) | null = null
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        getCurrentPosition: (ok: PositionCallback) => {
          resolveGeo = ok
        },
      },
    })

    const posted: Array<Record<string, unknown>> = []
    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.endsWith('/api/v1/ai/support/sessions') && init?.method === 'POST') {
          return jsonResponse({
            session_id: sid,
            owner_type: 'authenticated',
            preferred_language: 'en',
            expires_at: '2026-12-28T00:00:00Z',
          })
        }
        if (url.includes(`/sessions/${sid}/messages`) && init?.method === 'POST') {
          const body = JSON.parse(String(init.body)) as Record<string, unknown>
          posted.push(body)
          if (body.task_transition === 'new_draft') {
            return jsonResponse(
              makeMsgResp(sid, {
                reply: 'Started a fresh draft.',
                active_draft_id: 'drf_second',
                draft_version: 1,
                draft_summaries: [
                  makeSummary('drf_first', 'First', 1, { is_active: false, lifecycle_stage: 'suspended' }),
                  makeSummary('drf_second', 'Second', 1, { is_active: true }),
                ],
              }),
            )
          }
          return jsonResponse(
            makeMsgResp(sid, {
              reply: 'Requesting location.',
              client_action: 'request_live_location',
              active_draft_id: 'drf_first',
              draft_version: 1,
              draft_summaries: [makeSummary('drf_first', 'First', 1)],
            }),
          )
        }
        return jsonResponse({})
      }),
    )

    render(<CitizenSupportCompanion variant="inline" authToken="jwt-test" userId="u-4" />)
    const box = screen.getByRole('textbox')
    fireEvent.change(box, { target: { value: 'Broken footpath near market.' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))

    await waitFor(() => {
      expect(resolveGeo).not.toBeNull()
    })

    // User starts a new conversation while browser geolocation prompt is still pending
    fireEvent.click(screen.getByRole('button', { name: /\+ New conversation/i }))
    const callsAfterReset = posted.length

    // Now the old geolocation prompt resolves late — must NOT fire a follow-up targeting drf_first!
    resolveGeo!({
      coords: { latitude: 21.14, longitude: 79.08, accuracy: 10 },
    } as GeolocationPosition)
    await new Promise((r) => setTimeout(r, 40))
    expect(posted.length).toBe(callsAfterReset)
  })
})
