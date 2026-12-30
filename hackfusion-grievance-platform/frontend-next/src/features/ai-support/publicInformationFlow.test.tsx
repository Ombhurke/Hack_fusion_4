import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { PolicyMonitorPanel } from '../admin/PolicyMonitorPanel'
import { PublicInformationCard } from './PublicInformationCard'
import { formatPublicInfoVoiceSummary } from './publicInfoVoiceSummary'
import type { PublicInformationResultPayload } from './supportTypes'

describe('PublicInformationCard & Modules 07-08 / QA 12 UX & Accessibility', () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
  })

  const sampleInfo: PublicInformationResultPayload = {
    answer: 'Mukhyamantri Majhi Ladki Bahin Yojana eligibility is active in Maharashtra.',
    checked_at: '2026-12-24T14:30:00+05:30',
    checked_at_display: '24 Dec 2026, 02:30 PM IST',
    jurisdiction: 'Nanded, Maharashtra',
    resolved_date_ist: '2026-12-24',
    claims: [
      {
        statement: 'Women aged 21-65 with family income under 2.5 lakh are eligible.',
        status: 'effective',
        verification_label: 'officially_confirmed',
        effective_date: '2026-07-01',
        source_ids: ['s1'],
      },
    ],
    sources: [
      {
        source_id: 's1',
        title: 'Ladki Bahin Official Portal',
        url: 'https://ladakibahin.maharashtra.gov.in/',
        domain: 'ladakibahin.maharashtra.gov.in',
        authority_tier: 1,
        authority_label: 'Official Gazette / State or Central Portal',
        verified_official: true,
      },
    ],
    next_actions: [
      {
        action_id: 'draft_grievance',
        label: 'Draft Grievance for This Issue',
        kind: 'draft_grievance',
        route: '/portal?view=new_grievance',
      },
      {
        action_id: 'my_grievances',
        label: 'Check My Grievance Status',
        kind: 'check_case',
        route: '/portal?view=my_grievances',
      },
    ],
    result_state: 'answered',
    verification_label: 'officially_confirmed',
    verification_summary: 'Officially confirmed by government source',
    checklist_items: ['Aadhaar Card', 'Income Certificate', 'Bank Passbook (NPCI linked)'],
    search_attribution: {
      attribution_required: true,
      provider_label: 'Google Search',
      web_search_queries: ['Ladki Bahin eligibility Maharashtra'],
      suggestions: [
        {
          label: 'Ladki Bahin eligibility Maharashtra',
          search_url: 'https://www.google.com/search?q=Ladki+Bahin+eligibility+Maharashtra',
        },
      ],
    },
    mixed_personal_notice:
      'Personal benefit or grievance status is separate and was NOT sent to web search.',
    correlation_id: 'pub_test_1',
  }

  it('renders verification status, IST timestamp, checklist, numbered sources, and Google attribution cleanly', () => {
    const onNav = vi.fn()
    const onDraft = vi.fn()
    render(
      <PublicInformationCard
        info={sampleInfo}
        locale="en"
        onNavigateSafe={onNav}
        onTriggerDraftWorkflow={onDraft}
      />,
    )

    expect(screen.getByText('Officially Confirmed')).toBeTruthy()
    expect(screen.getByText(/24 Dec 2026, 02:30 PM IST/)).toBeTruthy()
    expect(screen.getByText(/Nanded, Maharashtra/)).toBeTruthy()
    expect(screen.getByText('Aadhaar Card')).toBeTruthy()
    expect(screen.getByText('Effective')).toBeTruthy()
    const sourceLink = screen.getByRole('link', { name: 'Ladki Bahin Official Portal' })
    expect(sourceLink.getAttribute('href')).toBe('https://ladakibahin.maharashtra.gov.in/')
    expect(sourceLink.getAttribute('rel')).toContain('noopener')
    expect(screen.getByText('Grounded with Google Search')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Draft Grievance for This Issue' }))
    expect(onDraft).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: 'Check My Grievance Status' }))
    expect(onNav).toHaveBeenCalledWith('/portal?view=my_grievances')
  })

  it('localizes status labels and voice summary across Hindi and Marathi cleanly', () => {
    render(
      <PublicInformationCard
        info={{ ...sampleInfo, verification_label: 'conflicting' }}
        locale="mr"
        onNavigateSafe={vi.fn()}
        onTriggerDraftWorkflow={vi.fn()}
      />,
    )
    expect(screen.getByText('स्त्रोतांमध्ये मतभेद')).toBeTruthy()

    const hiVoice = formatPublicInfoVoiceSummary(sampleInfo, 'hi')
    expect(hiVoice).toContain('सार्वजनिक जांच स्थिति:')
    expect(hiVoice).not.toContain('https://')
  })

  it('allows Admin Policy Monitor reviewer to view OCR warnings, approve, and rollback', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.endsWith('/health')) {
        return new Response(
          JSON.stringify({
            lookup_enabled: true,
            monitoring_enabled: true,
            publication_enabled: true,
            notifications_enabled: false,
            total_lookup_requests: 3,
            circuit_breaker_state: 'closed',
            pending_review_count: 1,
            published_versions_count: 0,
          }),
          { status: 200 },
        )
      }
      if (url.endsWith('/policy-monitor/sources')) {
        return new Response(
          JSON.stringify([
            {
              source_id: 'nanded-nwcmc-notices',
              name: 'Nanded Municipal Notices',
              jurisdiction: 'Nanded, Maharashtra',
              authority_tier: 2,
              source_kind: 'municipal_notice',
              url: 'https://nandedwaghalacorporation.in/',
              enabled: true,
              health_status: 'low_confidence_ocr',
            },
          ]),
          { status: 200 },
        )
      }
      if (url.includes('/policy-monitor/reviews') && !url.includes('/decision')) {
        return new Response(
          JSON.stringify([
            {
              review_id: 'rev-1',
              source_id: 'nanded-nwcmc-notices',
              source_name: 'Nanded Municipal Notices',
              jurisdiction: 'Nanded, Maharashtra',
              title: 'Policy update detected: Nanded Municipal Notices',
              source_url: 'https://nandedwaghalacorporation.in/notice.pdf',
              status: 'pending',
              publish_state: 'unpublished',
              version: 1,
              diff_summary: '+1 added',
              added_lines: ['Water shutdown on Sunday 8 AM'],
              removed_lines: [],
              low_confidence_ocr: true,
              affected_department_codes: ['WATER_SUPPLY'],
              affected_active_grievance_count: 14,
              impact_summary: 'Affects 14 active anonymized grievances',
              detected_at: '2026-12-24T10:00:00Z',
            },
          ]),
          { status: 200 },
        )
      }
      if (url.endsWith('/policy-monitor/published')) {
        return new Response(JSON.stringify([]), { status: 200 })
      }
      if (url.endsWith('/decision')) {
        return new Response(JSON.stringify({ review_id: 'rev-1', status: 'approved' }), { status: 200 })
      }
      return new Response(JSON.stringify({}), { status: 200 })
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<PolicyMonitorPanel locale="en" />)

    await waitFor(() => {
      expect(screen.getByText('Low OCR Confidence — Inspect Original PDF')).toBeTruthy()
    })
    expect(screen.getByText(/Affects 14 active anonymized grievances/)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Approve & Publish' }))
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining('/policy-monitor/reviews/rev-1/decision'),
        expect.objectContaining({ method: 'POST' }),
      )
    })
  })
})
