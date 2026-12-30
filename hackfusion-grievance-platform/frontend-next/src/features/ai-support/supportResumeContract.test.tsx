import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CitizenSupportCompanion } from './CitizenSupportCompanion'
import { SESSION_STORAGE_KEY } from './supportCompanionTypes'
import type {
  GrievanceDraftProgressState,
  GrievanceDraftSummary,
  SupportMessageResponse,
  SupportSessionResponse,
} from './supportTypes'

const WATER_DRAFT: GrievanceDraftProgressState = {
  draft_id: 'drf_water_01',
  version: 2,
  active: false,
  stage: 'gathering_info',
  lifecycle_stage: 'suspended',
  category_id: 'C003',
  category_name: 'Water Supply',
  subcategory: 'Pipeline leakage',
  department_name: 'Water Supply Department',
  jurisdiction_id: 'TALUKA-NAGPUR-URBAN',
  taluka_name: 'Nagpur Urban',
  locality: 'Dharampeth Lane 4',
  latitude: null,
  longitude: null,
  location_source: 'current_turn_text',
  location_confirmed: true,
  attachment_ids: [],
  missing_fields: [],
  known_facts: { issue: 'pipeline leak' },
  qa_rounds: 1,
}

const ROAD_DRAFT: GrievanceDraftProgressState = {
  draft_id: 'drf_road_02',
  version: 4,
  active: true,
  stage: 'ready_to_prefill',
  lifecycle_stage: 'ready_to_review',
  category_id: 'C001',
  category_name: 'Roads and Potholes',
  subcategory: 'Road damage',
  department_name: 'Public Works Department',
  jurisdiction_id: 'TALUKA-KAMPTEE',
  taluka_name: 'Kamptee',
  locality: 'Station Road, Kamptee',
  latitude: 21.2266,
  longitude: 79.1904,
  accuracy_metres: 12.5,
  location_captured_at: '2026-12-25T08:00:00Z',
  location_source: 'live_gps_confirmed',
  location_confirmed: true,
  attachment_ids: [],
  missing_fields: [],
  known_facts: { issue: 'deep pothole' },
  qa_rounds: 2,
}

const TWO_DRAFT_SUMMARIES: GrievanceDraftSummary[] = [
  {
    draft_id: 'drf_water_01',
    label: 'Water Supply (Nagpur Urban)',
    stage: 'gathering_info',
    lifecycle_stage: 'suspended',
    version: 2,
    category_name: 'Water Supply',
    department_name: 'Water Supply Department',
    taluka_name: 'Nagpur Urban',
    locality: 'Dharampeth Lane 4',
    location_source: 'current_turn_text',
    location_confirmed: true,
    evidence_status: 'not_decided',
    attachment_count: 0,
    is_active: false,
    submission_ref: null,
  },
  {
    draft_id: 'drf_road_02',
    label: 'Roads and Potholes (Kamptee)',
    stage: 'ready_to_prefill',
    lifecycle_stage: 'ready_to_review',
    version: 4,
    category_name: 'Roads and Potholes',
    department_name: 'Public Works Department',
    taluka_name: 'Kamptee',
    locality: 'Station Road, Kamptee',
    location_source: 'live_gps_confirmed',
    location_confirmed: true,
    evidence_status: 'not_decided',
    attachment_count: 0,
    is_active: true,
    submission_ref: null,
  },
]

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('CitizenSupportCompanion resume contract', () => {
  beforeEach(() => {
    window.sessionStorage.clear()
    vi.restoreAllMocks()
  })

  afterEach(() => {
    cleanup()
    window.sessionStorage.clear()
  })

  it('restores two independent drafts, version, and confirmed GPS provenance across reload and rejected turns', async () => {
    const sid = '11111111-2222-3333-4444-555555555555'
    window.sessionStorage.setItem(
      SESSION_STORAGE_KEY,
      JSON.stringify({ sessionId: sid, anonToken: null }),
    )

    const postedBodies: Array<Record<string, unknown>> = []

    const resumedSession: SupportSessionResponse = {
      session_id: sid,
      owner_type: 'authenticated',
      preferred_language: 'en',
      expires_at: '2026-12-26T08:00:00Z',
      active_draft_id: 'drf_road_02',
      draft_version: 4,
      draft_summaries: TWO_DRAFT_SUMMARIES,
      conversation_state: {
        active_intent: 'support.grievance_drafting',
        active_task: 'grievance_drafting',
        preferred_language: 'en',
        active_draft_id: 'drf_road_02',
        draft_state: ROAD_DRAFT,
        drafts: {
          drf_water_01: WATER_DRAFT,
          drf_road_02: ROAD_DRAFT,
        },
        draft_order: ['drf_water_01', 'drf_road_02'],
      },
      messages: [
        {
          message_id: 'm1',
          session_id: sid,
          turn_index: 0,
          role: 'assistant',
          content: 'Both drafts are saved. Continue whenever you are ready.',
          language: 'en',
          citations: [],
          tool_calls_summary: [],
          created_at: '2026-12-25T08:00:00Z',
        },
      ],
    }

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const method = (init?.method ?? 'GET').toUpperCase()
      if (method === 'GET' && url.includes(`/ai/support/sessions/${sid}`)) {
        return jsonResponse(resumedSession)
      }
      if (method === 'POST' && url.includes(`/ai/support/sessions/${sid}/messages`)) {
        const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>
        postedBodies.push(body)

        if (body.task_transition === 'switch_draft') {
          const switchedSummaries: GrievanceDraftSummary[] = TWO_DRAFT_SUMMARIES.map((s) => ({
            ...s,
            is_active: s.draft_id === 'drf_water_01',
          }))
          const resp: SupportMessageResponse = {
            message_id: 'm3',
            session_id: sid,
            intent: 'support.grievance_drafting',
            confidence_band: 'high',
            clarification_needed: false,
            reply: 'Switched back to Water Supply (Nagpur Urban).',
            language: 'en',
            citations: [],
            suggested_actions: [],
            tool_executions: [],
            draft_state: { ...WATER_DRAFT, active: true, lifecycle_stage: 'gathering_info' },
            active_draft_id: 'drf_water_01',
            draft_version: 2,
            draft_summaries: switchedSummaries,
            emergency_bypass_triggered: false,
            handoff_recommended: false,
            fallback_used: false,
            trace_id: 'tr_switch',
          }
          return jsonResponse(resp)
        }

        const offTopicResp: SupportMessageResponse = {
          message_id: `m-${postedBodies.length + 1}`,
          session_id: sid,
          intent: 'support.out_of_scope',
          confidence_band: 'high',
          clarification_needed: false,
          reply: 'I can only help with civic grievances and LokSuno services.',
          language: 'en',
          citations: [],
          suggested_actions: [],
          tool_executions: [],
          draft_state: ROAD_DRAFT,
          active_draft_id: 'drf_road_02',
          draft_version: 4,
          draft_summaries: TWO_DRAFT_SUMMARIES,
          emergency_bypass_triggered: false,
          handoff_recommended: false,
          fallback_used: false,
          trace_id: 'tr_offtopic',
        }
        return jsonResponse(offTopicResp)
      }
      return jsonResponse({}, 404)
    })

    render(
      <CitizenSupportCompanion
        authToken="test-jwt"
        userId="citizen-1"
        variant="inline"
      />,
    )

    // Both drafts and active GPS provenance are hydrated immediately on mount
    await waitFor(() => {
      expect(screen.getByText('Roads and Potholes (Kamptee)')).toBeTruthy()
    })
    expect(screen.getByText('GPS confirmed')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Continue Water Supply (Nagpur Urban)' })).toBeTruthy()

    // Sending an off-topic turn sends authoritative active draft ID, version, and restored GPS
    const input = screen.getByRole('textbox')
    fireEvent.change(input, { target: { value: 'Order me a burger instead.' } })
    fireEvent.submit(input.closest('form') as HTMLFormElement)

    await waitFor(() => {
      expect(screen.getByText('I can only help with civic grievances and LokSuno services.')).toBeTruthy()
    })
    expect(postedBodies[0].target_draft_id).toBe('drf_road_02')
    expect(postedBodies[0].expected_draft_version).toBe(4)
    const firstClientCtx = postedBodies[0].client_context as Record<string, unknown>
    expect(firstClientCtx.gps_available).toBe(true)
    expect(firstClientCtx.gps_latitude).toBe(21.2266)
    expect(firstClientCtx.gps_longitude).toBe(79.1904)

    // Both drafts remain intact after the rejected/off-topic turn
    expect(screen.getByText('Roads and Potholes (Kamptee)')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Continue Water Supply (Nagpur Urban)' })).toBeTruthy()

    // Switch to Draft 1 (Nagpur Urban manual location) — must NOT carry over Kamptee GPS
    fireEvent.click(screen.getByRole('button', { name: 'Continue Water Supply (Nagpur Urban)' }))
    await waitFor(() => {
      expect(screen.getByText('Switched back to Water Supply (Nagpur Urban).')).toBeTruthy()
    })
    expect(postedBodies[1].task_transition).toBe('switch_draft')
    expect(postedBodies[1].target_draft_id).toBe('drf_water_01')
    expect(screen.getByText('Manual location')).toBeTruthy()

    // Next turn targets draft 1 version 2 and has NO leaked Kamptee GPS
    fireEvent.change(input, { target: { value: 'Still leaking near lane 4.' } })
    fireEvent.submit(input.closest('form') as HTMLFormElement)
    await waitFor(() => {
      expect(postedBodies.length).toBe(3)
    })
    expect(postedBodies[2].target_draft_id).toBe('drf_water_01')
    expect(postedBodies[2].expected_draft_version).toBe(2)
    const thirdClientCtx = postedBodies[2].client_context as Record<string, unknown>
    expect(thirdClientCtx.gps_available).toBeNull()
    expect(thirdClientCtx.gps_latitude).toBeNull()
  })

  it('never treats unconfirmed saved location as confirmed live GPS on reload', async () => {
    const sid = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
    window.sessionStorage.setItem(
      SESSION_STORAGE_KEY,
      JSON.stringify({ sessionId: sid, anonToken: null }),
    )

    const unconfirmedDraft: GrievanceDraftProgressState = {
      ...WATER_DRAFT,
      draft_id: 'drf_unconf_01',
      active: true,
      version: 3,
      latitude: 21.1458,
      longitude: 79.0882,
      location_source: 'saved_profile_suggestion',
      location_confirmed: false,
    }
    const unconfirmedSummary: GrievanceDraftSummary = {
      draft_id: 'drf_unconf_01',
      label: 'Water Supply (Nagpur Urban)',
      stage: 'gathering_info',
      lifecycle_stage: 'awaiting_location_confirmation',
      version: 3,
      category_name: 'Water Supply',
      department_name: 'Water Supply Department',
      taluka_name: 'Nagpur Urban',
      locality: 'Dharampeth Lane 4',
      location_source: 'saved_profile_suggestion',
      location_confirmed: false,
      evidence_status: 'not_decided',
      attachment_count: 0,
      is_active: true,
      submission_ref: null,
    }

    const postedClientContexts: Array<Record<string, unknown>> = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const method = (init?.method ?? 'GET').toUpperCase()
      if (method === 'GET' && url.includes(`/ai/support/sessions/${sid}`)) {
        return jsonResponse({
          session_id: sid,
          owner_type: 'authenticated',
          preferred_language: 'en',
          expires_at: '2026-12-26T08:00:00Z',
          active_draft_id: 'drf_unconf_01',
          draft_version: 3,
          draft_summaries: [unconfirmedSummary],
          conversation_state: {
            active_task: 'grievance_drafting',
            active_draft_id: 'drf_unconf_01',
            draft_state: unconfirmedDraft,
            drafts: { drf_unconf_01: unconfirmedDraft },
            draft_order: ['drf_unconf_01'],
          },
          messages: [],
        } satisfies SupportSessionResponse)
      }
      if (method === 'POST' && url.includes(`/ai/support/sessions/${sid}/messages`)) {
        const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>
        postedClientContexts.push((body.client_context as Record<string, unknown>) ?? {})
        return jsonResponse({
          message_id: 'm10',
          session_id: sid,
          intent: 'support.grievance_drafting',
          confidence_band: 'high',
          clarification_needed: true,
          reply: 'Please confirm your location.',
          language: 'en',
          citations: [],
          suggested_actions: [],
          tool_executions: [],
          draft_state: unconfirmedDraft,
          active_draft_id: 'drf_unconf_01',
          draft_version: 3,
          draft_summaries: [unconfirmedSummary],
          emergency_bypass_triggered: false,
          handoff_recommended: false,
          fallback_used: false,
          trace_id: 'tr_unconf',
        } satisfies SupportMessageResponse)
      }
      return jsonResponse({}, 404)
    })

    render(
      <CitizenSupportCompanion
        authToken="test-jwt"
        userId="citizen-1"
        variant="inline"
      />,
    )

    await waitFor(() => {
      expect(screen.getByText('Location needed')).toBeTruthy()
    })
    expect(screen.queryByText('GPS confirmed')).toBeNull()

    const input = screen.getByRole('textbox')
    fireEvent.change(input, { target: { value: 'The pipe is leaking badly.' } })
    fireEvent.submit(input.closest('form') as HTMLFormElement)

    await waitFor(() => {
      expect(postedClientContexts.length).toBe(1)
    })
    expect(postedClientContexts[0].gps_available).toBeNull()
    expect(postedClientContexts[0].gps_latitude).toBeNull()
  })
})
