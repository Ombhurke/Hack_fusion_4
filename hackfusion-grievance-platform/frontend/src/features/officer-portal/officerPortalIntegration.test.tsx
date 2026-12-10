import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LocaleProvider } from '../../i18n/LocaleContext'
import * as adminApi from '../../services/adminApi'
import { setAuthClientForTests } from '../../services/authService'
import type { OfficerQueueCaseCardItem } from '../../types/officer'
import { AdminOperationsPage } from '../admin/AdminOperationsPage'
import { OfficerAnalyticsHubPage } from './OfficerAnalyticsHubPage'
import { OfficerCaseWorkspace } from './OfficerCaseWorkspace'
import { OfficerEscalationsReviewPage } from './OfficerEscalationsReviewPage'
import { getOfficerNavItems } from './officerNav'

function mockOfficerAuth() {
  setAuthClientForTests({
    signInWithOtp: vi.fn().mockResolvedValue({ data: { user: null, session: null }, error: null }),
    getSession: vi.fn().mockResolvedValue({
      data: {
        session: {
          access_token: 'mock-officer-token',
          user: {
            id: '00000000-0000-4000-8000-000000000201',
            email: 'officer@example.gov.in',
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

const SAMPLE_CASE: OfficerQueueCaseCardItem = {
  id: '00000000-0000-4000-8000-000000009001',
  tracking_ref: 'LS-2026-W001',
  title: 'Burst main pipeline near Ward 7',
  public_summary: 'Water logging reported near Ward 7 crossing.',
  category_id: '00000000-0000-4000-8000-00000000c001',
  category_name: 'Water Supply',
  subcategory: 'Pipeline leakage',
  department_id: '00000000-0000-4000-8000-00000000d001',
  department_name: 'Water Supply Department',
  jurisdiction_id: '00000000-0000-4000-8000-00000000a001',
  taluka_name: 'Nanded',
  locality: 'Ward 7 crossing',
  canonical_status: 'ASSIGNED',
  status_label: 'Assigned',
  priority: 'HIGH',
  sla_due_at: '2026-12-03T12:00:00Z',
  assigned_officer_id: '00000000-0000-4000-8000-000000000201',
  is_assigned_to_me: true,
  is_sensitive: false,
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-01T11:00:00Z',
}

afterEach(() => {
  cleanup()
  setAuthClientForTests(null)
  vi.restoreAllMocks()
})

describe('Officer Portal unified abstraction & Admin Ops separation', () => {
  it('streamlines officer sidebar into 7 unified items without redundant page links', () => {
    const items = getOfficerNavItems('/officer/escalations')
    const hrefs = items.map((i) => i.href)
    expect(hrefs).toEqual([
      '/officer',
      '/officer/priority',
      '/officer/workload',
      '/officer/calendar',
      '/officer/analytics',
      '/officer/escalations',
      '/officer/ai-capabilities',
    ])
    expect(hrefs).not.toContain('/officer/ai-workbench')
    expect(hrefs).not.toContain('/officer/field-capture')
    expect(hrefs).not.toContain('/officer/ai-supervisor')
    expect(hrefs).not.toContain('/officer/governance')
    expect(hrefs).not.toContain('/officer/corrections')
    expect(hrefs).not.toContain('/officer/audit')
    expect(hrefs).not.toContain('/officer/scorecards')
    expect(hrefs).not.toContain('/officer/trends')
    expect(hrefs).not.toContain('/officer/pivot')
    expect(hrefs).not.toContain('/officer/map')
    expect(items.find((i) => i.href === '/officer/escalations')?.active).toBe(true)

    const analyticsItems = getOfficerNavItems('/officer/trends')
    expect(analyticsItems.find((i) => i.href === '/officer/analytics')?.active).toBe(true)
  })

  it('includes Ask Department AI deep-link and switches across all 5 case workspace tabs cleanly', () => {
    mockOfficerAuth()
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/staff')) {
        return new Response(JSON.stringify({ staff: [] }), { status: 200 })
      }
      return new Response(JSON.stringify({}), { status: 200 })
    })

    render(
      <LocaleProvider>
        <OfficerCaseWorkspace item={SAMPLE_CASE} onClose={vi.fn()} />
      </LocaleProvider>,
    )

    expect(screen.getByText('LS-2026-W001')).toBeInTheDocument()
    const askAiLink = screen.getByRole('link', { name: 'Ask Department AI' })
    expect(askAiLink).toHaveAttribute(
      'href',
      '/officer/ai-capabilities?trackingRef=LS-2026-W001',
    )

    fireEvent.click(screen.getByRole('tab', { name: 'Internal Notes & Citizen Thread (O12/C8)' }))
    expect(screen.getByRole('heading', { name: 'Citizen–Department Thread (C8)' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('tab', { name: 'Privacy & Evidence Redaction (P4/P5/C2)' }))
    expect(screen.getByRole('button', { name: 'Generate Safe Derivatives' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Open Redaction Editor' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('tab', { name: 'Event Replay & AI Copilot (V10/B06)' }))
    expect(screen.getByRole('button', { name: 'Run Officer Copilot' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Audit Diff (P2)' }))
    expect(screen.getByRole('tab', { name: 'Audit History & Diff' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
  })

  it('renders unified Reviews & Escalations, Analytics Hub, and Admin Operations tabs', async () => {
    mockOfficerAuth()
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({}), { status: 200 }))
    vi.spyOn(adminApi, 'verifyAdminMe').mockResolvedValue({
      user_id: 'admin-1',
      email: 'admin@nanded.gov.in',
      is_admin: true,
    })

    const escalationsRender = render(<OfficerEscalationsReviewPage />)
    expect(
      screen.getByRole('heading', { name: 'Reviews, Approvals & SLA Escalations' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Triage & Routing' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'SLA Escalations' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Closure & Disputes' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Citizen Corrections' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'AI Approvals' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Related Incidents' })).toBeInTheDocument()
    escalationsRender.unmount()

    const analyticsRender = render(<OfficerAnalyticsHubPage />)
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Analytics & Geo Reports' })).toBeInTheDocument()
    })
    expect(screen.getByRole('tab', { name: 'Performance' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Scorecards' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Trends' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Pivot & Drilldown' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Map Operations' })).toBeInTheDocument()
    analyticsRender.unmount()

    render(<AdminOperationsPage />)
    await waitFor(() => {
      expect(
        screen.getByRole('heading', { name: 'Compliance & System Operations' }),
      ).toBeInTheDocument()
    })
    expect(screen.getByRole('tab', { name: 'AI Jobs & Department Splits' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'RBAC Access Matrix' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Retention & Legal Holds' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Email Outbox Monitor' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Open311 GeoReport Adapter' })).toBeInTheDocument()
  })
})
