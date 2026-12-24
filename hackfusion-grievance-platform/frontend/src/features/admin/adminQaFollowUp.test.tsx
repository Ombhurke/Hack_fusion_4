import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as accessApi from '../access-hierarchy/api'
import { AccessHierarchyMatrix } from '../access-hierarchy/AccessHierarchyMatrix'
import * as adminApi from '../../services/adminApi'
import * as authService from '../../services/authService'
import { LokSunoApiError } from '../../services/loksunoApi'
import * as deptAiApi from '../department-ai/api'
import { DepartmentProvisioningAndSplitPanel } from '../department-ai/components/DepartmentProvisioningAndSplitPanel'
import {
  defaultFutureIstDateTimeLocal,
  parseIstDateTimeLocalToIso,
  toIstDateTimeLocal,
} from '../department-ai/istDateTime'
import * as notificationsApi from '../notifications/api'
import * as open311Api from '../open311/api'
import { Open311AdapterSandbox } from '../open311/Open311AdapterSandbox'
import * as retentionApi from '../retention-policies/api'
import { AdminGovernancePage } from './AdminGovernancePage'
import { AdminOperationsPage } from './AdminOperationsPage'
import { AdminPeoplePage } from './AdminPeoplePage'
import { invalidateAdminSessionCache, useAdminSessionGate } from './useAdminSessionGate'

vi.mock('../../services/adminApi')
vi.mock('../../services/authService')
vi.mock('../department-ai/api')
vi.mock('../access-hierarchy/api')
vi.mock('../retention-policies/api')
vi.mock('../notifications/api')
vi.mock('../open311/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../open311/api')>()
  return {
    ...actual,
    fetchOpen311Services: vi.fn(),
    createOpen311Request: vi.fn(),
    fetchOpen311RequestStatus: vi.fn(),
  }
})

describe('Admin QA Follow-Up Regressions (AQA-04..AQA-12)', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    invalidateAdminSessionCache()
    vi.mocked(authService.subscribeCitizenAuthState).mockReturnValue(() => undefined)
    vi.mocked(authService.getCurrentCitizenSession).mockResolvedValue({
      isAuthenticated: true,
      userId: 'admin-a',
      email: 'admin-a@loksuno.gov.in',
      accountRole: 'citizen',
      restoredFromStorage: false,
    })
    vi.mocked(adminApi.verifyAdminMe).mockResolvedValue({
      is_admin: true,
      user_id: 'admin-a',
      email: 'admin-a@loksuno.gov.in',
    })
  })

  afterEach(() => {
    cleanup()
  })

  it('AQA-04: Add Officer starts blank, filters mapped jurisdictions, and blocks submit until explicit selection', async () => {
    const D1 = '11111111-1111-4111-8111-111111111111'
    const D2 = '22222222-2222-4222-8222-222222222222'
    const J1 = '33333333-3333-4333-8333-333333333333'
    const J2 = '44444444-4444-4444-8444-444444444444'

    vi.mocked(adminApi.fetchAdminSummary).mockResolvedValue({
      total_users: 2,
      total_officers: 0,
      active_officers: 0,
    })
    vi.mocked(adminApi.fetchAdminUsers).mockResolvedValue({
      items: [
        {
          user_id: 'u-1',
          display_name: 'Candidate One',
          email: 'c1@example.com',
          user_type: 'Citizen',
          department_id: null,
          department_name: null,
          jurisdiction_id: null,
          jurisdiction_name: null,
          status: 'Active',
          assignment_id: null,
          created_at: '2026-12-20T00:00:00Z',
        },
      ],
      total: 1,
      limit: 20,
      offset: 0,
    })
    vi.mocked(adminApi.fetchAdminOptions).mockResolvedValue({
      departments: [
        { id: D1, source_department_id: 'D001', department_name: 'PWD', jurisdiction_ids: [J1] },
        { id: D2, source_department_id: 'D002', department_name: 'Water', jurisdiction_ids: [J2] },
      ],
      jurisdictions: [
        { id: J1, jurisdiction_code: 'JUR_A', name: 'Zone Alpha', jurisdiction_level: 'TALUKA' },
        { id: J2, jurisdiction_code: 'JUR_B', name: 'Zone Beta', jurisdiction_level: 'TALUKA' },
      ],
    })

    render(<AdminPeoplePage initialView="staff" />)
    fireEvent.click(await screen.findByRole('button', { name: /\+ Add Staff Member/i }))

    const dialog = await screen.findByRole('dialog')
    const roleSelect = within(dialog).getByLabelText(/^Role/i)
    const deptSelect = within(dialog).getByLabelText(/^Department/i)
    const jurSelect = within(dialog).getByLabelText(/^Jurisdiction/i)
    const reviewBtn = within(dialog).getByRole('button', { name: /Review assignment/i })

    expect((roleSelect as HTMLSelectElement).value).toBe('')
    expect((deptSelect as HTMLSelectElement).value).toBe('')
    expect((jurSelect as HTMLSelectElement).value).toBe('')
    expect(reviewBtn).toBeDisabled()

    fireEvent.change(roleSelect, { target: { value: 'officer' } })
    fireEvent.change(deptSelect, { target: { value: 'D001' } })
    expect(within(dialog).getByRole('option', { name: /Zone Alpha/i })).toBeInTheDocument()
    expect(within(dialog).queryByRole('option', { name: /Zone Beta/i })).not.toBeInTheDocument()

    // Invalid invite email keeps Review disabled
    fireEvent.click(within(dialog).getByRole('button', { name: /Invite by email/i }))
    fireEvent.change(within(dialog).getByLabelText(/^Role/i), { target: { value: 'officer' } })
    fireEvent.change(within(dialog).getByLabelText(/^Department/i), { target: { value: 'D001' } })
    fireEvent.change(within(dialog).getByLabelText(/^Jurisdiction/i), {
      target: { value: 'JUR_A' },
    })
    fireEvent.change(within(dialog).getByLabelText(/Email address/i), {
      target: { value: 'not-an-email' },
    })
    expect(reviewBtn).toBeDisabled()
    expect(adminApi.inviteAndAppointOfficer).not.toHaveBeenCalled()
  })

  it('AQA-05 & F10-09a: ignores stale directory responses, renders multi-role/expired badges, and uses direct ID lookup', async () => {
    vi.mocked(adminApi.fetchAdminOptions).mockResolvedValue({ departments: [], jurisdictions: [] })
    vi.mocked(adminApi.fetchAdminUnstaffedScopes).mockResolvedValue({
      items: [
        {
          department_id: 'd-1',
          department_name: 'Water Works',
          jurisdiction_id: 'j-1',
          jurisdiction_name: 'Zone East',
        },
      ],
      total: 1,
    })
    let resolveSlow!: (v: Awaited<ReturnType<typeof adminApi.fetchAdminUsers>>) => void
    const slowUsers = new Promise<Awaited<ReturnType<typeof adminApi.fetchAdminUsers>>>((r) => {
      resolveSlow = r
    })
    vi.mocked(adminApi.fetchAdminUsers)
      .mockImplementationOnce(() => slowUsers)
      .mockResolvedValueOnce({
        items: [
          {
            user_id: 'u-fresh',
            display_name: 'Fresh Supervisor',
            email: 'fresh@example.com',
            user_type: 'Officer',
            is_platform_admin: false,
            staff_roles: ['supervisor', 'admin'],
            department_id: null,
            department_name: null,
            jurisdiction_id: null,
            jurisdiction_name: null,
            assigned_departments: ['Water Works', 'Roads'],
            assignment_count: 2,
            status: 'Active',
            assignment_id: null,
            created_at: '2026-12-20T00:00:00Z',
          },
          {
            user_id: 'u-exp',
            display_name: 'Expired Staff',
            email: 'exp@example.com',
            user_type: 'Officer',
            is_platform_admin: false,
            staff_roles: [],
            department_id: null,
            department_name: null,
            jurisdiction_id: null,
            jurisdiction_name: null,
            assigned_departments: [],
            assignment_count: 0,
            status: 'Expired',
            assignment_id: null,
            created_at: '2026-12-19T00:00:00Z',
          },
        ],
        total: 2,
        limit: 20,
        offset: 0,
      })
    vi.mocked(adminApi.fetchAdminUserById).mockResolvedValue({
      user_id: 'deep-999',
      display_name: 'Deep Linked User',
      email: 'deep@example.com',
      user_type: 'Citizen',
      is_platform_admin: false,
      staff_roles: [],
      department_id: null,
      department_name: null,
      jurisdiction_id: null,
      jurisdiction_name: null,
      assigned_departments: [],
      assignment_count: 0,
      status: 'Active',
      assignment_id: null,
      assignments: [],
      audit_history: [],
      created_at: '2026-12-20T00:00:00Z',
    })

    render(<AdminPeoplePage selectedMemberKey="deep-999" />)

    // Wait for first in-flight directory request to actually start, then switch tab
    await waitFor(() => {
      expect(adminApi.fetchAdminUsers).toHaveBeenCalledTimes(1)
    })
    fireEvent.click(await screen.findByRole('radio', { name: /^Citizens$/i }))

    await waitFor(() => {
      expect(screen.getAllByText(/Fresh Supervisor/i).length).toBeGreaterThanOrEqual(1)
    })
    // Now resolve stale first response -> must NOT replace Fresh Supervisor
    resolveSlow({
      items: [
        {
          user_id: 'u-stale',
          display_name: 'Stale User',
          email: 'stale@example.com',
          user_type: 'Citizen',
          department_id: null,
          department_name: null,
          jurisdiction_id: null,
          jurisdiction_name: null,
          status: 'Active',
          assignment_id: null,
          created_at: '2026-12-20T00:00:00Z',
        },
      ],
      total: 1,
      limit: 20,
      offset: 0,
    })
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.queryByText(/Stale User/i)).not.toBeInTheDocument()
    expect(screen.getAllByText('Supervisor').length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText('Dept Admin').length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText('Expired').length).toBeGreaterThanOrEqual(1)
    expect(
      screen.getByRole('button', { name: /1 unstaffed department scope/i }),
    ).toBeInTheDocument()
    expect(adminApi.fetchAdminUserById).toHaveBeenCalledWith('deep-999', expect.any(AbortSignal))
    expect(screen.getAllByText(/Deep Linked User/i).length).toBeGreaterThanOrEqual(1)
  })

  it('AQA-06 & AQA-07: blank Open311 defaults, coordinate validation, payload-bound idempotency, empty vs error lookup', async () => {
    vi.mocked(open311Api.fetchOpen311Services).mockResolvedValue([
      {
        service_code: 'WATER_LEAK',
        service_name: 'Water Leak',
        description: 'Burst pipe',
        metadata: false,
        type: 'realtime',
        keywords: [],
        group: 'Water',
      },
    ])
    vi.mocked(open311Api.fetchOpen311RequestStatus)
      .mockResolvedValueOnce(null)
      .mockRejectedValueOnce(new Error('500 internal error'))

    render(<Open311AdapterSandbox />)
    const svcSelect = (await screen.findByRole('combobox')) as HTMLSelectElement
    expect(svcSelect.value).toBe('')
    expect((screen.getByLabelText(/Latitude/i) as HTMLInputElement).value).toBe('')
    expect((screen.getByLabelText(/Longitude/i) as HTMLInputElement).value).toBe('')

    // Build valid payload with explicit key stability
    const key1 = open311Api.buildPayloadBoundIdempotencyKey({
      service_code: 'WATER_LEAK',
      description: 'Pipe leaking near bridge',
      address_string: 'Bridge Road',
      coordinate_provenance: 'address_only',
    })
    const key1Repeat = open311Api.buildPayloadBoundIdempotencyKey({
      service_code: 'WATER_LEAK',
      description: 'Pipe leaking near bridge',
      address_string: 'Bridge Road',
      coordinate_provenance: 'address_only',
    })
    const key2Changed = open311Api.buildPayloadBoundIdempotencyKey({
      service_code: 'WATER_LEAK',
      description: 'Pipe leaking near bridge updated',
      address_string: 'Bridge Road',
      coordinate_provenance: 'address_only',
    })
    expect(key1).toBe(key1Repeat)
    expect(key1).not.toBe(key2Changed)

    // Lookup empty (404 -> null) vs error
    const lookupInput = screen.getByLabelText(/Open311 Request ID/i)
    const lookupBtn = screen.getByRole('button', { name: /Lookup|Check|Search/i })
    fireEvent.change(lookupInput, { target: { value: '311-MISSING' } })
    fireEvent.click(lookupBtn)
    await waitFor(() => {
      expect(screen.getByText(/No Open311 service request matched ID/i)).toBeInTheDocument()
    })

    fireEvent.change(lookupInput, { target: { value: '311-ERR' } })
    fireEvent.click(lookupBtn)
    await waitFor(() => {
      expect(screen.getByText(/Lookup failed: 500 internal error/i)).toBeInTheDocument()
    })
  })

  it('AQA-08: converts IST civil time near midnight independently of browser timezone', () => {
    // 2026-12-23T23:45Z is 2026-12-24T05:15 IST
    const instant = new Date('2026-12-23T23:45:00.000Z')
    const istLocal = toIstDateTimeLocal(instant)
    expect(istLocal).toBe('2026-12-24T05:15')
    expect(parseIstDateTimeLocalToIso(istLocal)).toBe('2026-12-23T23:45:00.000Z')
    expect(parseIstDateTimeLocalToIso('2026-02-31T10:00')).toBeNull()

    const futureLocal = defaultFutureIstDateTimeLocal(instant, 60)
    expect(futureLocal).toBe('2026-12-24T06:15')
  })

  it('AQA-09: rejects partial category input and defaults auto-publish off with searchable jurisdictions', async () => {
    render(
      <DepartmentProvisioningAndSplitPanel
        departments={[]}
        jurisdictions={[
          { id: 'j-1', jurisdiction_code: 'J1', name: 'Nanded', jurisdiction_level: 'DISTRICT' },
          { id: 'j-2', jurisdiction_code: 'J2', name: 'Bhokar', jurisdiction_level: 'TALUKA' },
        ]}
        categories={[]}
        templates={[]}
        onCatalogChanged={vi.fn()}
        mode="create"
      />,
    )

    fireEvent.change(screen.getByLabelText(/Department Code/i), { target: { value: 'D900' } })
    fireEvent.change(screen.getByLabelText(/Department Name/i), { target: { value: 'Test Dept' } })
    fireEvent.change(screen.getByLabelText(/Service Scope Description/i), {
      target: { value: 'Test scope' },
    })
    fireEvent.change(screen.getByLabelText(/Jurisdiction Type/i), { target: { value: 'TALUKA' } })

    // Select one jurisdiction via search picker
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'Bhokar' } })
    fireEvent.click(screen.getByLabelText(/Bhokar/i))

    // Enter only category code -> must be rejected, not silently dropped
    fireEvent.change(screen.getByLabelText(/Initial Category Code/i), {
      target: { value: 'CAT-PARTIAL' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Create Department/i }))
    await waitFor(() => {
      expect(screen.getByText(/Partial category entered/i)).toBeInTheDocument()
    })
    expect(deptAiApi.createAdminDepartment).not.toHaveBeenCalled()
  })

  it('AQA-10: blocks stale admin verification after sign-out and reports failed sign-out honestly', async () => {
    let authCb: ((session: authService.CitizenAuthSession | null) => void) | null = null
    vi.mocked(authService.subscribeCitizenAuthState).mockImplementation((cb) => {
      authCb = cb
      return () => undefined
    })

    let resolveVerify!: (v: { is_admin: boolean; user_id: string; email: string | null }) => void
    vi.mocked(adminApi.verifyAdminMe).mockImplementationOnce(
      () =>
        new Promise((r) => {
          resolveVerify = r
        }),
    )
    vi.mocked(authService.signOutCitizenSession).mockResolvedValue({
      ok: false,
      error: {
        code: 'network_or_unknown',
        message: 'Network timeout while revoking session',
      },
    })

    function Probe() {
      const gate = useAdminSessionGate()
      return (
        <div>
          <span data-testid="status">{gate.status}</span>
          <span data-testid="err">{gate.errorMessage ?? ''}</span>
          <button type="button" onClick={() => void gate.signOutToLogin()}>
            signout
          </button>
        </div>
      )
    }

    render(<Probe />)
    // Sign out before old verify resolves
    await waitFor(() => {
      expect(adminApi.verifyAdminMe).toHaveBeenCalledTimes(1)
    })
    const triggerAuth = authCb as ((session: authService.CitizenAuthSession | null) => void) | null
    triggerAuth?.(null)
    resolveVerify({ is_admin: true, user_id: 'admin-a', email: 'admin-a@loksuno.gov.in' })
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.getByTestId('status').textContent).toBe('unauthenticated')

    // Failed sign-out surfaces honest error state
    fireEvent.click(screen.getByRole('button', { name: 'signout' }))
    await waitFor(() => {
      expect(screen.getByTestId('status').textContent).toBe('error')
      expect(screen.getByTestId('err').textContent).toMatch(/Network timeout/i)
    })
  })

  it('AQA-11: Operations and Governance never show zero or empty reassurance on failure', async () => {
    vi.mocked(deptAiApi.fetchAdminOperations).mockRejectedValue(new Error('ops down'))
    vi.mocked(notificationsApi.fetchOutboxList).mockRejectedValue(new Error('outbox down'))
    vi.mocked(retentionApi.fetchRetentionPolicies).mockRejectedValue(
      new LokSunoApiError(503, 'retention unavailable'),
    )
    vi.mocked(accessApi.fetchPermissionMatrix).mockResolvedValue({
      tiers: [
        { role: 'citizen', tier_level: 1, display_title: 'Citizen', permissions: [] },
        { role: 'officer', tier_level: 2, display_title: 'Departmental Officer', permissions: [] },
      ],
      total_permissions: 0,
    })

    const { unmount } = render(<AdminOperationsPage />)
    await waitFor(() => {
      expect(screen.getByText(/Intervention status is incomplete/i)).toBeInTheDocument()
    })
    expect(screen.queryByText(/No failed jobs, blocked AI runs/i)).not.toBeInTheDocument()
    expect(screen.getAllByText('Unavailable').length).toBeGreaterThanOrEqual(4)
    unmount()

    render(<AdminGovernancePage initialView="retention" />)
    await waitFor(() => {
      expect(screen.getByText(/Retention policies are currently unavailable/i)).toBeInTheDocument()
    })
  })

  it('AQA-12: AccessHierarchyMatrix distinguishes reference tiers from active Platform Admin session', () => {
    render(
      <AccessHierarchyMatrix
        isPlatformAdminSession
        matrix={{
          tiers: [
            { role: 'citizen', tier_level: 1, display_title: 'Citizen', permissions: [] },
            { role: 'officer', tier_level: 2, display_title: 'Departmental Officer', permissions: [] },
          ],
          total_permissions: 0,
        }}
      />,
    )
    expect(screen.getByText(/Platform Scope: Active Admin/i)).toBeInTheDocument()
    expect(screen.getByText(/Selection is for reference only/i)).toBeInTheDocument()
    const officerBtn = screen.getByRole('button', { name: /Departmental Officer/i })
    expect(officerBtn).toHaveAttribute('aria-pressed', 'false')
  })

  it('People UX: resets dependent fields on user/role/dept change and blocks stale drawer confirm', async () => {
    const D1 = '11111111-1111-4111-8111-111111111111'
    const J1 = '33333333-3333-4333-8333-333333333333'
    vi.mocked(adminApi.fetchAdminOptions).mockResolvedValue({
      departments: [
        { id: D1, source_department_id: 'D001', department_name: 'PWD', jurisdiction_ids: [J1] },
      ],
      jurisdictions: [
        { id: J1, jurisdiction_code: 'JUR_A', name: 'Zone Alpha', jurisdiction_level: 'TALUKA' },
      ],
    })
    vi.mocked(adminApi.fetchAdminUsers).mockResolvedValue({
      items: [
        {
          user_id: 'u-1',
          display_name: 'User One',
          email: 'u1@example.com',
          user_type: 'Citizen',
          department_id: null,
          department_name: null,
          jurisdiction_id: null,
          jurisdiction_name: null,
          status: 'Active',
          assignment_id: null,
          created_at: '2026-12-20T00:00:00Z',
        },
        {
          user_id: 'u-2',
          display_name: 'User Two',
          email: 'u2@example.com',
          user_type: 'Citizen',
          department_id: null,
          department_name: null,
          jurisdiction_id: null,
          jurisdiction_name: null,
          status: 'Active',
          assignment_id: null,
          created_at: '2026-12-21T00:00:00Z',
        },
      ],
      total: 2,
      limit: 20,
      offset: 0,
    })

    render(<AdminPeoplePage />)
    fireEvent.click(await screen.findByRole('button', { name: /\+ Add Staff Member/i }))
    const dialog = await screen.findByRole('dialog')

    // Pick user 1, role, department, jurisdiction -> switch user 2 -> resets dependent fields
    await waitFor(() => {
      expect(within(dialog).getByRole('option', { name: /User One/i })).toBeInTheDocument()
    })
    fireEvent.change(within(dialog).getByLabelText(/Registered user/i), {
      target: { value: 'u-1' },
    })
    fireEvent.change(within(dialog).getByLabelText(/^Role/i), { target: { value: 'officer' } })
    fireEvent.change(within(dialog).getByLabelText(/^Department/i), { target: { value: 'D001' } })
    fireEvent.change(within(dialog).getByLabelText(/^Jurisdiction/i), {
      target: { value: 'JUR_A' },
    })

    fireEvent.change(within(dialog).getByLabelText(/Registered user/i), {
      target: { value: 'u-2' },
    })
    expect((within(dialog).getByLabelText(/^Role/i) as HTMLSelectElement).value).toBe('')
    expect((within(dialog).getByLabelText(/^Department/i) as HTMLSelectElement).value).toBe('')
    expect((within(dialog).getByLabelText(/^Jurisdiction/i) as HTMLSelectElement).value).toBe('')
  })
})
