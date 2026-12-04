import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { setAuthClientForTests } from '../../services/authService'
import type { OfficerQueueCaseCardItem } from '../../types/officer'
import { OfficerCaseWorkspace } from './OfficerCaseWorkspace'
import { OfficerEscalationsReviewPage } from './OfficerEscalationsReviewPage'
import { OfficerFieldCapturePage } from './OfficerFieldCapturePage'
import { OfficerGovernanceHubPage } from './OfficerGovernanceHubPage'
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

describe('Officer Portal unified integration', () => {
  it('exposes integrated navigation links for escalations, field capture, and governance hub', () => {
    const items = getOfficerNavItems('/officer/governance')
    const hrefs = items.map((i) => i.href)
    expect(hrefs).toContain('/officer')
    expect(hrefs).toContain('/officer/escalations')
    expect(hrefs).toContain('/officer/field-capture')
    expect(hrefs).toContain('/officer/governance')
    expect(items.find((i) => i.href === '/officer/governance')?.active).toBe(true)
  })

  it('switches across all 4 integrated case workspace tabs cleanly', () => {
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
    fireEvent.click(screen.getByRole('tab', { name: 'Internal Notes & Citizen Thread (O12/C8)' }))
    expect(screen.getByRole('heading', { name: 'Citizen–Department Thread (C8)' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('tab', { name: 'Privacy & Evidence Redaction (P4/P5/C2)' }))
    expect(screen.getByRole('button', { name: 'Generate Safe Derivatives' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Open Redaction Editor' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('tab', { name: 'Event Replay & AI Copilot (V10/B06)' }))
    expect(screen.getByRole('button', { name: 'Run Officer Copilot' })).toBeInTheDocument()
  })

  it('renders OfficerEscalationsReviewPage, OfficerFieldCapturePage, and OfficerGovernanceHubPage tabs', () => {
    mockOfficerAuth()
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({}), { status: 200 }))

    const { unmount } = render(<OfficerEscalationsReviewPage />)
    expect(
      screen.getByRole('heading', { name: 'SLA Escalations & Supervisor Review' }),
    ).toBeInTheDocument()
    unmount()

    const fieldRender = render(<OfficerFieldCapturePage />)
    expect(screen.getByRole('heading', { name: 'Offline Field Staff Capture (I7)' })).toBeInTheDocument()
    fieldRender.unmount()

    render(<OfficerGovernanceHubPage />)
    expect(
      screen.getByRole('heading', { name: 'Governance, Privacy & Integrations Hub' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'RBAC Access Matrix (P6)' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Retention & Legal Holds (P8)' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Email Outbox Monitor (I3)' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Open311 GeoReport v2 (I1)' })).toBeInTheDocument()
  })
})
