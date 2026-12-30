import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LocaleProvider } from '../../i18n/LocaleContext'
import * as loksunoApi from '../../services/loksunoApi'
import { ConversationalDraftStudio } from '../ai-case/ConversationalDraftStudio'
import * as aiCaseApi from '../ai-case/api'
import { CitizenSupportCompanion } from './CitizenSupportCompanion'

describe('D2 Day 4: Mobile intake, confirmation, retry recovery, and separate tracking', () => {
  const originalInnerWidth = window.innerWidth

  beforeEach(() => {
    vi.restoreAllMocks()
    window.sessionStorage.clear()
    window.history.replaceState({}, '', '/?view=my_grievances')
    Object.defineProperty(window, 'innerWidth', {
      configurable: true,
      writable: true,
      value: 375,
    })
  })

  afterEach(() => {
    cleanup()
    vi.unstubAllGlobals()
    Object.defineProperty(window, 'innerWidth', {
      configurable: true,
      writable: true,
      value: originalInnerWidth,
    })
  })

  it('supports mobile viewport drafting and recovers via Retry without changing draft_id', async () => {
    vi.spyOn(loksunoApi, 'fetchCategoryCatalog').mockResolvedValue([
      {
        category_id: 'C003',
        category_name: 'Water Supply',
        subcategory: 'Pipeline leakage',
        responsible_department_id: 'dept-water',
        responsible_department_code: 'D002',
        responsible_department_name: 'Water Supply Department',
        sla_days: 3,
        default_priority: 'HIGH',
        sensitive: false,
        identity_hiding: false,
      },
    ])
    vi.spyOn(loksunoApi, 'fetchJurisdictionCatalog').mockResolvedValue([
      {
        id: '00000000-0000-4000-8000-000000000101',
        jurisdiction_code: 'TALUKA-NANDED',
        name: 'Nanded',
        jurisdiction_level: 'TALUKA',
      },
    ])

    vi.spyOn(aiCaseApi, 'prepareCaseDraft').mockResolvedValue({
      draft_id: 'draft-mobile-retry-1',
      citizen_user_id: 'cit-mobile-1',
      language_code: 'mr',
      title: 'शिवाजी नगर पाणी गळती',
      description: 'शिवाजी नगर भागात पाणी पाइपलाइन फुटली आहे.',
      suggested_category_id: 'C003',
      suggested_priority: 'HIGH',
      location: {
        broad_locality: 'शिवाजी नगर',
        broad_taluka: 'Nanded',
        address_text: 'शिवाजी नगर, Nanded',
        citizen_confirmed: false,
      },
      evidence_ids: [],
      evidence_summaries: [],
      missing_info_prompts: [],
      field_states: { title: 'suggested' },
      requires_explicit_submission: true,
      is_submitted: false,
    })

    const submitSpy = vi
      .spyOn(aiCaseApi, 'submitCaseDraftExplicitly')
      .mockRejectedValueOnce(new Error('Temporary network timeout during submission'))
      .mockResolvedValueOnce({
        draft_id: 'draft-mobile-retry-1',
        grievance_id: '11111111-1111-4111-8111-111111111111',
        grievance_reference: 'LS-2026-MOBILE01',
        status: 'SUBMITTED',
      })

    render(
      <LocaleProvider>
        <ConversationalDraftStudio />
      </LocaleProvider>,
    )

    fireEvent.change(screen.getByLabelText(/Describe Your Issue/i), {
      target: { value: 'शिवाजी नगर भागात पाणी पाइपलाइन फुटली आहे.' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Prepare AI Draft/i }))

    await waitFor(() => {
      expect(screen.getByDisplayValue('शिवाजी नगर पाणी गळती')).toBeInTheDocument()
    })

    // First submit fails transiently
    fireEvent.click(screen.getByRole('button', { name: /Confirm & Submit Grievance/i }))

    await waitFor(() => {
      expect(screen.getByText(/Temporary network timeout during submission/)).toBeInTheDocument()
    })
    expect(screen.queryByText(/LS-2026-MOBILE01/)).not.toBeInTheDocument()

    // Click Retry and confirm the same draft_id is submitted once recovered
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    await waitFor(() => {
      expect(screen.getByText(/LS-2026-MOBILE01/)).toBeInTheDocument()
    })
    expect(submitSpy).toHaveBeenCalledTimes(2)
    expect(submitSpy.mock.calls[0]?.[0]).toBe('draft-mobile-retry-1')
    expect(submitSpy.mock.calls[1]?.[0]).toBe('draft-mobile-retry-1')
  })

  it('recovers Sahayak chat message failures on mobile via Retry button', async () => {
    let messageCalls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: RequestInfo | URL) => {
        const urlStr = String(url)
        if (urlStr.endsWith('/sessions')) {
          return new Response(
            JSON.stringify({
              session_id: '22222222-2222-4222-8222-222222222222',
              owner_type: 'anonymous',
              preferred_language: 'en',
              anonymous_session_token: 'anon-mobile-tok',
              expires_at: '2026-12-30T23:00:00Z',
              messages: [],
            }),
            { status: 201 },
          )
        }
        if (urlStr.endsWith('/messages')) {
          messageCalls += 1
          if (messageCalls <= 2) {
            return new Response(JSON.stringify({ detail: 'Transient gateway timeout' }), {
              status: 503,
            })
          }
          return new Response(
            JSON.stringify({
              message_id: '33333333-3333-4333-8333-333333333333',
              session_id: '22222222-2222-4222-8222-222222222222',
              intent: 'support.submission_guidance',
              confidence_band: 'high',
              clarification_needed: true,
              reply: 'Please confirm your street and taluka so I can prepare your grievance.',
              language: 'en',
              citations: [],
              suggested_actions: [],
              tool_executions: [],
              handoff_recommended: false,
            }),
            { status: 200 },
          )
        }
        return new Response('{}', { status: 404 })
      }),
    )

    render(
      <LocaleProvider>
        <CitizenSupportCompanion />
      </LocaleProvider>,
    )

    fireEvent.click(screen.getByRole('button', { name: /Open LokSuno Support Assistant/i }))
    await waitFor(() => {
      expect(screen.getByPlaceholderText(/Ask LokSuno Sahayak/i)).toBeInTheDocument()
    })

    fireEvent.change(screen.getByPlaceholderText(/Ask LokSuno Sahayak/i), {
      target: { value: 'Water pipe leaking near Degloor Road' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
      },
      { timeout: 3000 },
    )

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    await waitFor(() => {
      expect(
        screen.getByText(/Please confirm your street and taluka so I can prepare your grievance\./),
      ).toBeInTheDocument()
    })
    expect(messageCalls).toBe(3)
  })

  it('sends Idempotency-Key on explicit submit, retries 503 with backoff, and never retries 422 validation errors', async () => {
    let transientAttempts = 0
    const seenKeys: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
        const hdrs = (init?.headers ?? {}) as Record<string, string>
        if (hdrs['Idempotency-Key']) seenKeys.push(hdrs['Idempotency-Key'])
        transientAttempts += 1
        if (transientAttempts === 1) {
          return new Response(JSON.stringify({ detail: 'Upstream busy' }), { status: 503 })
        }
        return new Response(
          JSON.stringify({
            draft_id: 'draft-idem-99',
            grievance_id: '99999999-9999-4999-8999-999999999999',
            grievance_reference: 'LS-2026-IDEM99',
            status: 'SUBMITTED',
            replayed: true,
          }),
          { status: 200 },
        )
      }),
    )

    const res = await aiCaseApi.submitCaseDraftExplicitly('draft-idem-99', {
      locality: 'Degloor Road',
    })
    expect(transientAttempts).toBe(2)
    expect(seenKeys).toEqual(['ai-draft-draft-idem-99', 'ai-draft-draft-idem-99'])
    expect(res.replayed).toBe(true)

    // 422 permanent validation error must fail immediately without retries
    let validationAttempts = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        validationAttempts += 1
        return new Response(
          JSON.stringify({ detail: 'Incomplete draft: location is required.' }),
          { status: 422 },
        )
      }),
    )

    await expect(aiCaseApi.submitCaseDraftExplicitly('draft-bad-422')).rejects.toThrow(
      /Draft submission failed \(422\): Incomplete draft: location is required\./,
    )
    expect(validationAttempts).toBe(1)
  })
})
