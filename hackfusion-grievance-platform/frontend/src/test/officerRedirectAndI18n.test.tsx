import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CitizenPortal } from '../features/citizen-portal/CitizenPortal'
import { LiveWardQueueCard } from '../features/citizen-portal/LiveWardQueueCard'
import { CitizenActivityTimeline } from '../features/activity-timeline'
import { CitizenVoiceActionCard } from '../features/voice/VoicePortalWidgets'
import * as loksunoApi from '../services/loksunoApi'
import * as voiceBridgeApi from '../features/voice/voiceBridgeApi'
import { AdminOperationsPage } from '../features/admin/AdminOperationsPage'
import { getAdminNavItems } from '../features/admin/adminNav'
import * as useAdminSessionGateMod from '../features/admin/useAdminSessionGate'
import * as deptAiApi from '../features/department-ai/api'
import * as notifApi from '../features/notifications/api'
import { OfficerCommandCenterPage } from '../features/officer-portal/OfficerCommandCenterPage'
import { LocaleProvider } from '../i18n/LocaleContext'
import { getOfficerNavItems } from '../features/officer-portal/officerNav'
import { formatOfficerWelcomeMessage } from '../features/officer-portal/officerWelcome'
import { createTranslator } from '../i18n/i18n'
import { setAuthClientForTests } from '../services/authService'
import * as group2Api from '../features/officer-portal/group2Api'

describe('Officer redirect flash prevention and native officer i18n', () => {
  const originalLocation = window.location

  afterEach(() => {
    cleanup()
    setAuthClientForTests(null)
    window.localStorage.clear()
    window.sessionStorage.clear()
    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: originalLocation,
    })
    vi.restoreAllMocks()
  })

  it('keeps neutral verifying state and redirects officers straight to /officer without rendering Citizen Portal', async () => {
    const replaceSpy = vi.fn()
    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: {
        ...originalLocation,
        pathname: '/auth/callback',
        search: '',
        href: 'http://127.0.0.1:5173/auth/callback',
        origin: 'http://127.0.0.1:5173',
        replace: replaceSpy,
        assign: vi.fn(),
      },
    })

    setAuthClientForTests({
      signInWithOtp: vi.fn().mockResolvedValue({ data: { user: null, session: null }, error: null }),
      getSession: vi.fn().mockResolvedValue({
        data: {
          session: {
            access_token: 'mock-officer-token',
            user: {
              id: '00000000-0000-4000-8000-000000000901',
              email: 'officer.test@example.com',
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

    let resolveRole!: (response: Response) => void
    const rolePromise = new Promise<Response>((resolve) => {
      resolveRole = resolve
    })

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.endsWith('/api/v1/role')) {
        return rolePromise
      }
      if (url.endsWith('/api/v1/me/profile')) {
        return new Response(
          JSON.stringify({
            id: '00000000-0000-4000-8000-000000000901',
            email: 'officer.test@example.com',
            display_name: 'Jay Officer',
            preferred_language: 'en',
            profile_complete: true,
            account_role: 'officer',
          }),
          { status: 200 },
        )
      }
      return new Response(JSON.stringify({ detail: 'Not found' }), { status: 404 })
    })

    render(<CitizenPortal />)

    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        expect.stringContaining('/api/v1/role'),
        expect.anything(),
      )
    })

    expect(screen.queryByRole('heading', { name: /How can we help you\?/i })).not.toBeInTheDocument()
    expect(screen.queryByText(/Fill a grievance form instead/i)).not.toBeInTheDocument()
    expect(
      fetchSpy.mock.calls.some(([input]) => String(input).includes('/api/v1/me/profile')),
    ).toBe(false)

    resolveRole(
      new Response(JSON.stringify({ is_officer: true, is_admin: false }), { status: 200 }),
    )

    await waitFor(() => {
      expect(replaceSpy).toHaveBeenCalledWith('/officer')
    })
    expect(screen.queryByRole('heading', { name: /How can we help you\?/i })).not.toBeInTheDocument()
  })

  it('translates officer navigation, welcome message, and Command Center UI into Marathi', async () => {
    const mrTranslator = createTranslator(undefined, 'mr')
    const mrNav = getOfficerNavItems('/officer', { t: mrTranslator.tDynamic })
    expect(mrNav.find((i) => i.id === 'command_center')?.label).toBe('कमांड सेंटर')
    expect(mrNav.find((i) => i.id === 'grievances')?.label).toBe('तक्रारी')
    expect(
      formatOfficerWelcomeMessage({
        userId: 'off-mr-1',
        actorDisplayName: 'जय',
        lastSignInAt: '2026-12-30T00:00:00Z',
        t: mrTranslator.tDynamic,
      }),
    ).toContain('जय')

    window.localStorage.setItem('loksuno.preauth_language', 'mr')

    setAuthClientForTests({
      signInWithOtp: vi.fn().mockResolvedValue({ data: { user: null, session: null }, error: null }),
      getSession: vi.fn().mockResolvedValue({
        data: {
          session: {
            access_token: 'mock-officer-token',
            user: {
              id: 'off-mr-1',
              email: 'officer.mr@example.com',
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

    vi.spyOn(group2Api, 'fetchOfficerCommandCenter').mockResolvedValue({
      actor_user_id: 'off-mr-1',
      actor_display_name: 'जय',
      primary_role: 'officer',
      selected_department_id: null,
      permitted_departments: [],
      metrics: {
        total_assigned: 4,
        total_in_scope: 10,
        newly_received: 2,
        pending_review: 3,
        high_priority: 1,
        critical_public_safety: 0,
        in_progress: 3,
        overdue: 1,
        resolved: 2,
        awaiting_verification: 1,
      },
      department_workload: [],
      sla_overview: {
        on_track: 5,
        due_soon_24h: 1,
        overdue: 1,
        critical_ack_overdue: 0,
        no_sla: 0,
        escalations_open: 0,
        on_track_pct: 85,
      },
      priority_distribution: [{ priority: 'HIGH', total_count: 3, active_count: 2 }],
      recent_activity: [],
      pending_actions: [],
      generated_at: new Date().toISOString(),
    })

    vi.spyOn(group2Api, 'fetchScheduleWorkspace').mockResolvedValue({
      start_date: '2026-12-28',
      end_date: '2027-01-18',
      schedules: [],
      pending_field_work: [],
      total_conflicts: 0,
      contractor_availability_note: 'No conflicts',
    })

    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify([]), { status: 200 }),
    )

    render(<OfficerCommandCenterPage />)

    await waitFor(() => {
      expect(screen.getByText('तुम्हाला नेमलेली एकूण प्रकरणे')).toBeInTheDocument()
      expect(screen.getByText('SLA कामगिरी आढावा')).toBeInTheDocument()
      expect(screen.getByText('विभागनिहाय कामाचा ताण')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'आकडेवारी रिफ्रेश करा' })).toBeInTheDocument()
    })
    expect(screen.getByText('85% SLA मर्यादेत')).toBeInTheDocument()
    expect(screen.queryByText('Total Assigned to You')).not.toBeInTheDocument()
  })

  it('translates Admin Operations page, admin nav, logo subtitle, and shell links into Marathi', async () => {
    const mrTranslator = createTranslator(undefined, 'mr')
    const mrAdminNav = getAdminNavItems('/admin/operations', mrTranslator.tDynamic)
    expect(mrAdminNav.find((i) => i.id === 'operations')?.label).toBe('संचालन')
    expect(mrAdminNav.find((i) => i.id === 'departments')?.label).toBe('विभाग')

    window.localStorage.setItem('loksuno.preauth_language', 'mr')

    vi.spyOn(useAdminSessionGateMod, 'useAdminSessionGate').mockReturnValue({
      status: 'authorized',
      email: 'admin@example.com',
      userId: 'adm-1',
      errorMessage: null,
      retry: vi.fn(),
      signOutToLogin: vi.fn(async () => {}),
    })

    vi.spyOn(deptAiApi, 'fetchAdminOperations').mockResolvedValue({
      providers: [{ configured: true } as never],
      employees: [],
      failed_or_dead_letter_jobs: [],
      active_or_blocked_runs: [],
      pending_approvals_count: 0,
      queue_health: { failed_jobs: 0, dead_letter_jobs: 2 } as never,
      worker_status: 'unknown',
      connector_health: { mailboxes_connected: 0, mailboxes_error: 0 },
    } as never)

    vi.spyOn(notifApi, 'fetchOutboxList').mockResolvedValue({
      items: [],
      total: 0,
      storage_mode: 'persisted',
    } as never)

    render(
      <LocaleProvider>
        <AdminOperationsPage />
      </LocaleProvider>,
    )

    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'संचालन' })).toBeInTheDocument()
      expect(screen.getByText('सक्रिय / अडलेले रन')).toBeInTheDocument()
      expect(screen.getByText('हस्तक्षेप आवश्यक')).toBeInTheDocument()
      expect(screen.getByText('रनटाइम सज्जता')).toBeInTheDocument()
      expect(screen.getAllByText('नागरिक तक्रार निवारण').length).toBeGreaterThan(0)
      expect(screen.getAllByText('मदत व सहाय्य').length).toBeGreaterThan(0)
    })
    expect(screen.getByRole('button', { name: 'रिफ्रेश' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 1, name: 'Operations' })).not.toBeInTheDocument()
  })

  it('translates LiveWardQueueCard, CitizenVoiceActionCard, and CitizenActivityTimeline into Marathi', async () => {
    window.localStorage.setItem('loksuno.preauth_language', 'mr')

    vi.spyOn(loksunoApi, 'fetchWardQueueStatus').mockResolvedValue({
      tracking_ref: 'LS-2026-MRTEST',
      processing_stage: 'Received and queued for triage',
      department_name: 'Water Supply Department',
      taluka_name: 'Nanded',
      contractor_status: null,
      expected_visit_window: null,
      queue_available: true,
      queue_position: 1,
      total_in_ward_queue: 2,
      latest_update_text: 'Queued for review.',
      latest_update_at: '2026-12-30T03:11:39Z',
    } as never)

    vi.spyOn(voiceBridgeApi, 'fetchVoiceReadiness').mockResolvedValue({
      integration_enabled: false,
      live_calls_enabled: false,
      provider_configured: false,
    } as never)

    render(
      <LocaleProvider>
        <LiveWardQueueCard trackingRef="LS-2026-MRTEST" />
        <CitizenVoiceActionCard trackingRef="LS-2026-MRTEST" canonicalStatus="TRIAGE_PENDING" />
        <CitizenActivityTimeline
          trackingRef="LS-2026-MRTEST"
          loadTimelineFn={async () => ({
            grievance_id: 'g-1',
            tracking_ref: 'LS-2026-MRTEST',
            current_status: 'SUBMITTED',
            current_status_label: 'Submitted',
            items: [
              {
                id: 'status:1',
                source: 'status_history',
                occurred_at: '2026-12-30T03:11:29Z',
                event_type: 'STATUS_TRANSITION',
                status_code: 'SUBMITTED',
                status_label: 'Submitted',
                actor_role: 'citizen',
                reason_code: 'CITIZEN_SUBMITTED',
                safe_note: null,
                safe_details: {},
              },
            ],
          })}
          fallbackHistory={[]}
        />
      </LocaleProvider>,
    )

    await waitFor(() => {
      expect(screen.getByText('थेट प्रभाग रांग')).toBeInTheDocument()
      expect(screen.getByText('प्रक्रिया टप्पा')).toBeInTheDocument()
      expect(screen.getByText('क्षेत्रीय पथक नेमणूक प्रलंबित')).toBeInTheDocument()
      expect(screen.getByText('अद्याप ठरवलेली नाही')).toBeInTheDocument()
      expect(screen.getByText('व्हॉइस स्थिती तपासणी')).toBeInTheDocument()
      expect(screen.getByText('बंद आहे')).toBeInTheDocument()
      expect(screen.getByText('स्थिती इतिहास')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'सर्व' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'स्थिती अद्यतने' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'महत्त्वाचे टप्पे' })).toBeInTheDocument()
      expect(screen.getByText('नागरिक')).toBeInTheDocument()
    })
  })
})
