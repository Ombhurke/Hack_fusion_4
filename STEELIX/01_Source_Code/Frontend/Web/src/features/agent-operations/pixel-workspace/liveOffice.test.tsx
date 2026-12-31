import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AdminLiveOfficePage } from './AdminLiveOfficePage'
import type {
  CaseTimelineResponse,
  LiveOfficeDepartmentsResponse,
  LiveOfficeSnapshotResponse,
  StationDetailResponse,
} from './liveOfficeApi'

const mockNavigateSpa = vi.fn()
const mockFetchDepartments = vi.fn<() => Promise<LiveOfficeDepartmentsResponse>>()
const mockFetchSnapshot = vi.fn<
  (deptId: string, params?: Record<string, unknown>) => Promise<LiveOfficeSnapshotResponse>
>()
const mockFetchStationDetail = vi.fn<
  (deptId: string, stationId: string) => Promise<StationDetailResponse>
>()
const mockFetchCaseTimeline = vi.fn<
  (deptId: string, caseId: string) => Promise<CaseTimelineResponse>
>()

vi.mock('../../admin/useAdminSessionGate', () => ({
  useAdminSessionGate: () => ({
    status: 'authorized',
    email: 'admin@loksuno.test',
    signOutToLogin: vi.fn(),
  }),
}))

vi.mock('../../ai-support/tourEngine', () => ({
  navigateSpa: (...args: unknown[]) => mockNavigateSpa(...args),
}))

vi.mock('./liveOfficeApi', async () => {
  const actual = await vi.importActual<typeof import('./liveOfficeApi')>('./liveOfficeApi')
  return {
    ...actual,
    fetchLiveOfficeDepartments: () => mockFetchDepartments(),
    fetchLiveOfficeSnapshot: (deptId: string, params?: Record<string, unknown>) =>
      mockFetchSnapshot(deptId, params),
    fetchLiveOfficeStationDetail: (deptId: string, stationId: string) =>
      mockFetchStationDetail(deptId, stationId),
    fetchLiveOfficeCaseTimeline: (deptId: string, caseId: string) =>
      mockFetchCaseTimeline(deptId, caseId),
  }
})

const makeSnapshot = (deptId: string, code: string, name: string, ref: string): LiveOfficeSnapshotResponse => ({
  department_id: deptId,
  department_code: code,
  department_name: name,
  service_scope: 'Municipal service',
  employee: {
    employee_id: `emp-${code}`,
    employee_name: `${code} AI Employee`,
    status: 'active',
    model_provider: 'gemini',
    model_name: 'gemini-2.5-flash',
    active_revision_id: 'rev-1',
    active_revision_number: 2,
    worker_freshness: 'unknown',
    daemon_heartbeat_available: false,
    last_heartbeat_at: null,
    heartbeat_age_seconds: null,
    last_job_activity_at: '2026-12-27T00:00:00Z',
    job_activity_age_seconds: 86400,
    current_station_id: 'avatar',
    current_activity_label: 'No Active Job',
    current_case_id: null,
    current_tracking_ref: null,
    active_tasks: [],
    instrumentation_note: 'No separate daemon heartbeat table.',
  },
  counts: {
    total_grievances: 1,
    active_tasks: 0,
    queued_jobs: 0,
    deferred_retry_jobs: 0,
    failed_or_dlq_jobs: 0,
    closed_case_failed_jobs: 2,
    waiting_cases: 1,
    armed_waits: 1,
    officer_review_cases: 1,
    pending_approvals: 0,
    trusted_memories: 3,
    pending_memories: 1,
    active_knowledge_docs: 2,
  },
  stations: [
    {
      station_id: 'comms',
      label: 'Communications PC',
      availability: 'ready',
      unavailable_reason: null,
      active_count: 0,
      queue_count: 0,
      waiting_count: 1,
      history_count: 4,
      archived_count: 0,
      is_employee_here: false,
      current_activity_label: 'Awaiting Reply',
      active_tracking_ref: ref,
      capabilities: [
        {
          capability_id: 'comms.gmail.email',
          station_id: 'comms',
          label: 'Department Gmail Coordination',
          contract_version: '1.0.0',
          availability: 'ready',
          reason: null,
          channel: 'email',
          provider: 'gmail',
        },
        {
          capability_id: 'comms.whatsapp.read',
          station_id: 'comms',
          label: 'WhatsApp Coordination (Plug-in Slot)',
          contract_version: '0.1.0',
          availability: 'not_available',
          reason: 'Read-side adapter boundary registered for future Twilio WhatsApp integration.',
          channel: 'whatsapp',
          provider: 'twilio',
        },
      ],
    },
  ],
  capabilities: [],
  grievances: [
    {
      case_id: `case-${code}`,
      tracking_ref: ref,
      title: `Sample ${code} grievance`,
      priority: 'HIGH',
      canonical_status: 'RESOLUTION_PENDING_REVIEW',
      workflow_phase: 'b05:CITIZEN_UNCERTAIN_OR_LATE_REVIEW',
      workflow_status: 'WAITING',
      epoch: 1,
      worker_job_state: null,
      activity_label: 'Awaiting Feedback',
      station_id: 'feedback',
      sla_due_at: '2026-12-30T00:00:00Z',
      is_sensitive: false,
      identity_hiding: false,
      updated_at: '2026-12-28T00:00:00Z',
    },
  ],
  grievances_total: 1,
  recent_activity: [],
  snapshot_watermark: '2026-12-28T00:00:00Z',
  read_only: true,
})

const makeStationDetail = (deptCode: string, stationId: string): StationDetailResponse => ({
  department_id: `id-${deptCode}`,
  department_code: deptCode,
  station_id: stationId as StationDetailResponse['station_id'],
  label: stationId === 'comms' ? 'Communications PC' : `${stationId} station`,
  availability: 'ready',
  unavailable_reason: null,
  capabilities:
    stationId === 'comms'
      ? [
          {
            capability_id: 'comms.whatsapp.read',
            station_id: 'comms',
            label: 'WhatsApp Coordination (Plug-in Slot)',
            contract_version: '0.1.0',
            availability: 'not_available',
            reason: 'Future Twilio WhatsApp integration slot.',
            channel: 'whatsapp',
            provider: 'twilio',
          },
        ]
      : [],
  live: [],
  decisions: [
    {
      decision_id: 'dec-1',
      case_id: `case-${deptCode}`,
      tracking_ref: `LS-${deptCode}-1`,
      explanation: '### Briefing\n\n- **Status**: Policy check paused before officer closure.',
      summary_excerpt: 'Policy check paused before officer closure.',
      is_markdown: true,
      evidence_summary: null,
      source_refs: ['policy:v1'],
      uncertainty: null,
      policy_result: 'WAITING',
      recommended_next_action: 'Officer review',
      timestamp: '2026-12-28T00:00:00Z',
      source_table: 'app.v4_workflow_threads',
      source_id: 'thr-1',
      link_path: null,
    },
  ],
  queue: [],
  history: [],
  communications:
    stationId === 'comms'
      ? [
          {
            record_id: 'cm-1',
            case_id: `case-${deptCode}`,
            tracking_ref: `LS-${deptCode}-1`,
            department_id: `id-${deptCode}`,
            epoch: 1,
            dispatch_id: 'disp-1',
            work_order_id: null,
            attempt: 1,
            channel: 'email',
            provider: 'gmail',
            direction: 'outbound',
            message_id: 'msg-1',
            receipt_id: 'rcpt-1',
            status: 'SENT',
            timestamp: '2026-12-28T00:00:00Z',
            sent_at: '2026-12-28T00:00:00Z',
            recipient_masked: 'om***1@gmail.com',
            subject: 'Field inspection request',
            assessment_ref: null,
            interpretation: null,
            interpretation_summary: 'Sent via authorized Gmail.',
            attachment_refs: [],
            blocker: null,
            next_wake_condition: 'contractor.reply_correlated',
            source_table: 'app.field_work_communications',
          },
        ]
      : [],
  history_total: 0,
  limit: 20,
  offset: 0,
  snapshot_watermark: '2026-12-28T00:00:00Z',
  read_only: true,
})

const makeTimeline = (deptCode: string, ref: string): CaseTimelineResponse => ({
  department_id: `id-${deptCode}`,
  department_code: deptCode,
  case_id: `case-${deptCode}`,
  tracking_ref: ref,
  title: `Sample ${deptCode} grievance`,
  priority: 'HIGH',
  canonical_status: 'RESOLUTION_PENDING_REVIEW',
  workflow_phase: 'b05:CITIZEN_UNCERTAIN_OR_LATE_REVIEW',
  workflow_status: 'WAITING',
  epoch: 1,
  worker_job_state: null,
  activity_label: 'Awaiting Feedback',
  sla_due_at: '2026-12-30T00:00:00Z',
  is_sensitive: false,
  identity_hiding: false,
  effective_citizen_outcome: 'unsure',
  epoch_groups: [{ epoch: 1, label: 'Epoch 1', event_count: 2, first_at: null, last_at: null }],
  events: [
    {
      event_id: 'ev-1',
      timestamp: '2026-12-28T00:00:00Z',
      epoch: 1,
      execution_group: 'e1:intake',
      station_id: 'intake',
      activity_label: 'Classifying Issue',
      category: 'status',
      actor_kind: 'system',
      status: 'COMPLETED',
      title: 'Grievance created',
      summary: 'Submitted via citizen portal.',
      memory_kind: null,
      memory_review_status: null,
      retrieved_count: null,
      tool_name: null,
      call_id: null,
      is_tool_receipt: false,
      source_table: 'app.grievances',
      source_id: 'g-1',
      duration_ms: 120,
      source_refs: ['g-1'],
      link_path: null,
      is_replay_safe: true,
    },
    {
      event_id: 'ev-2',
      timestamp: '2026-12-28T00:05:00Z',
      epoch: 1,
      execution_group: 'e1:comms',
      station_id: 'comms',
      activity_label: 'Sending Communications',
      category: 'communication',
      actor_kind: 'employee',
      status: 'SENT',
      title: 'Outbound coordination email sent',
      summary: 'Sent via Gmail.',
      memory_kind: null,
      memory_review_status: null,
      retrieved_count: null,
      tool_name: null,
      call_id: null,
      is_tool_receipt: false,
      source_table: 'app.field_work_communications',
      source_id: 'cm-1',
      duration_ms: 450,
      source_refs: ['cm-1'],
      link_path: null,
      is_replay_safe: true,
    },
  ],
  events_total: 2,
  latest_cursor: '2026-12-28T00:05:00Z|ev-2',
  has_more: false,
  truncated_sources: [],
  active_wait_summary: 'Waiting for OFFICER_WORK_ORDER_APPROVAL (epoch 1)',
  communications: [],
  snapshot_watermark: '2026-12-28T00:05:00Z',
  read_only: true,
  missing_instrumentation: [],
})

describe('AdminLiveOfficePage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    window.history.replaceState({}, '', '/admin/live-office')
    mockFetchDepartments.mockResolvedValue({
      items: [
        {
          department_id: 'id-D002',
          department_code: 'D002',
          department_name: 'Water Supply',
          service_scope: 'Water',
          is_active: true,
          employee_name: 'Water AI',
          employee_status: 'active',
          active_revision_number: 2,
          grievance_count: 1,
          active_task_count: 0,
          waiting_count: 1,
          officer_review_count: 1,
        },
        {
          department_id: 'id-D001',
          department_code: 'D001',
          department_name: 'Public Works',
          service_scope: 'Roads',
          is_active: true,
          employee_name: 'Roads AI',
          employee_status: 'active',
          active_revision_number: 1,
          grievance_count: 1,
          active_task_count: 0,
          waiting_count: 0,
          officer_review_count: 0,
        },
      ],
      snapshot_watermark: '2026-12-28T00:00:00Z',
    })
    mockFetchSnapshot.mockImplementation(async (deptId) =>
      deptId === 'id-D001'
        ? makeSnapshot('id-D001', 'D001', 'Public Works', 'LS-D001-9')
        : makeSnapshot('id-D002', 'D002', 'Water Supply', 'LS-D002-1'),
    )
    mockFetchStationDetail.mockImplementation(async (deptId, stationId) =>
      makeStationDetail(deptId === 'id-D001' ? 'D001' : 'D002', stationId),
    )
    mockFetchCaseTimeline.mockImplementation(async (deptId) =>
      deptId === 'id-D001'
        ? makeTimeline('D001', 'LS-D001-9')
        : makeTimeline('D002', 'LS-D002-1'),
    )
  })

  afterEach(cleanup)

  it('switches department cleanly, inspects Comms PC & WhatsApp slot, and switches inspector tabs', async () => {
    render(<AdminLiveOfficePage />)

    await waitFor(() => {
      expect(screen.getByText('LS-D002-1')).toBeInTheDocument()
    })

    // Click Comms PC station on the floor plan
    const commsBtn = screen.getByRole('button', { name: /Communications PC/i })
    fireEvent.click(commsBtn)

    await waitFor(() => {
      expect(screen.getByText(/Future Twilio WhatsApp integration slot/i)).toBeInTheDocument()
      expect(screen.getByText(/Field inspection request/i)).toBeInTheDocument()
    })

    // Switch inspector tab to Decisions
    fireEvent.click(screen.getByRole('tab', { name: /Decisions/i }))
    expect(screen.getByText(/Policy check paused before officer closure/i)).toBeInTheDocument()

    // Switch department to D001 and verify old case disappears
    fireEvent.change(screen.getByLabelText('Select department'), {
      target: { value: 'id-D001' },
    })

    await waitFor(() => {
      expect(screen.getByText('LS-D001-9')).toBeInTheDocument()
      expect(screen.queryByText('LS-D002-1')).not.toBeInTheDocument()
    })
  })

  it('opens read-only digital twin replay without mutating or moving live employee outside replay', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    render(<AdminLiveOfficePage />)

    await waitFor(() => {
      expect(screen.getByText('LS-D002-1')).toBeInTheDocument()
    })

    // Select grievance to inspect timeline
    fireEvent.click(screen.getByText('LS-D002-1'))

    await waitFor(() => {
      expect(screen.getByText(/Read-only timeline \(2 recorded event\(s\)\)/i)).toBeInTheDocument()
      expect(screen.getByText('Grievance created')).toBeInTheDocument()
    })

    // Live avatar stays unknown / no active job outside replay mode
    expect(
      screen.getByRole('button', { name: /AI Employee D002 AI Employee: Health unknown/i }),
    ).toBeInTheDocument()

    // Enter read-only replay -> Step 1 shows historical COMPLETED status + docked playback controls
    fireEvent.click(screen.getByRole('button', { name: /Replay timeline/i }))
    expect(screen.getByText(/Canonical status \(as of step\)/i)).toBeInTheDocument()
    expect(screen.getByText(/Current live state:/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /^Next$/i }))

    expect(screen.getByText(/Step 2 \/ 2/i)).toBeInTheDocument()
    expect(screen.getByText(/Historical replay \(read-only\)/i)).toBeInTheDocument()

    // Exit replay -> live avatar returns to Health unknown · No active job
    fireEvent.click(screen.getAllByRole('button', { name: /^Exit replay$/i })[0])
    expect(
      screen.getByRole('button', { name: /AI Employee D002 AI Employee: Health unknown/i }),
    ).toBeInTheDocument()

    // Zero mutating fetch calls performed (read-only GETs to voice operations are permitted)
    const mutatingCalls = fetchSpy.mock.calls.filter(([, init]) => {
      const method = (init?.method ?? 'GET').toUpperCase()
      return method !== 'GET' && method !== 'HEAD'
    })
    expect(mutatingCalls).toHaveLength(0)
    fetchSpy.mockRestore()
  })

  it('renders accessible workstation strip including Field & Visit and degraded Meta WA notice', async () => {
    const base = makeSnapshot('id-D002', 'D002', 'Water Supply', 'LS-D002-1')
    base.stations.push({
      station_id: 'field_ops',
      label: 'Field & Contractor Desk',
      availability: 'ready',
      unavailable_reason: null,
      active_count: 1,
      queue_count: 1,
      waiting_count: 0,
      history_count: 2,
      archived_count: 0,
      is_employee_here: false,
      current_activity_label: 'Accepted',
      active_tracking_ref: 'LS-D005-1',
      capabilities: [],
    })
    mockFetchSnapshot.mockResolvedValueOnce(base)
    mockFetchStationDetail.mockImplementation(async (deptId, stationId) => {
      const code = deptId === 'id-D001' ? 'D001' : 'D002'
      if (stationId === 'field_ops') {
        return {
          ...makeStationDetail(code, 'field_ops'),
          label: 'Field & Contractor Desk',
          live: [
            {
              item_id: 'ca:1',
              title: 'Ramesh Electricals',
              case_id: `case-${code}`,
              tracking_ref: `LS-${code}-1`,
              canonical_status: 'ASSIGNED',
              workflow_phase: null,
              epoch: null,
              worker_job_state: null,
              activity_label: 'Accepted',
              status: 'ACCEPTED',
              started_at: '2026-12-31T01:53:00Z',
              updated_at: '2026-12-31T01:54:00Z',
              blocker: null,
              source_table: 'app.contractor_assignments',
              source_id: '1',
              link_path: null,
              metadata: { visit: '2027-01-01 10:00–12:00' },
            },
          ],
        }
      }
      const d = makeStationDetail(code, stationId)
      if (stationId === 'comms') {
        d.capabilities = [
          {
            capability_id: 'comms.whatsapp.meta_cloud',
            station_id: 'comms',
            label: 'Meta WhatsApp Cloud Coordination',
            contract_version: '1.0.0',
            availability: 'degraded',
            reason: 'Missing META_WHATSAPP_PHONE_NUMBER_ID in this backend environment.',
            channel: 'whatsapp',
            provider: 'meta_cloud',
          },
        ]
      }
      return d
    })

    render(<AdminLiveOfficePage />)

    await waitFor(() => {
      expect(screen.getByRole('navigation', { name: /Workstation counters/i })).toBeInTheDocument()
    })

    // Click the Field & Visit button inside the accessible workstation strip
    fireEvent.click(
      screen.getByRole('navigation', { name: /Workstation counters/i }).querySelector('button:nth-of-type(5)')!,
    )
    await waitFor(() => {
      expect(screen.getByText('Ramesh Electricals')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: /Communications PC/i }))
    await waitFor(() => {
      expect(screen.getByText(/META_WHATSAPP_PHONE_NUMBER_ID/i)).toBeInTheDocument()
    })
  })
})
