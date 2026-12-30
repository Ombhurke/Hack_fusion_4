import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import axe from 'axe-core'
import React from 'react'
import { describe, expect, it, vi, beforeEach } from 'vitest'
import { WorkOrdersManagementPage } from './WorkOrdersManagementPage'
import * as workOrdersApi from './workOrdersApi'

vi.mock('react-leaflet', () => ({
  MapContainer: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="discovery-leaflet-map">{children}</div>
  ),
  TileLayer: () => <div data-testid="discovery-tile-layer" />,
  CircleMarker: ({ children }: { children?: React.ReactNode }) => (
    <div data-testid="discovery-circle-marker">{children}</div>
  ),
  Circle: () => <div data-testid="discovery-radius-circle" />,
  Popup: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
}))

vi.mock('../../services/authService', () => ({
  processAuthCallbackAndRestoreSession: vi.fn().mockResolvedValue({
    session: {
      isAuthenticated: true,
      userId: 'officer-1',
      email: 'officer@nanded.gov.in',
      accessToken: 'tok',
    },
  }),
  subscribeCitizenAuthState: vi.fn().mockReturnValue(() => {}),
  signOutAndRedirectToLogin: vi.fn(),
  getCurrentCitizenSession: vi.fn().mockReturnValue({
    isAuthenticated: true,
    userId: 'officer-1',
    email: 'officer@nanded.gov.in',
    accessToken: 'tok',
  }),
}))

const mockDirectory: workOrdersApi.ContractorDirectoryResponse = {
  departments: [
    {
      department_id: 'dept-1',
      department_name: 'Sanitation Department',
      service_scope: 'Drainage and waste',
    },
  ],
  jurisdictions: [],
  categories: [],
  contractors: [
    {
      id: 'con-1',
      department_id: 'dept-1',
      department_name: 'Sanitation Department',
      jurisdiction_id: null,
      jurisdiction_label: 'Nanded',
      zone_or_ward: 'Ward 12',
      full_name: 'Nanded Sanitation Unit',
      email: 'unit@nanded.in',
      email_valid: true,
      whatsapp_phone: '+919665486040',
      whatsapp_phone_valid: true,
      designation: 'Drainage Contractor',
      field_team: 'Unit A',
      responsibilities: 'Drainage clearance',
      skills: ['drainage clearance'],
      service_categories: ['C003'],
      availability_status: 'AVAILABLE',
      max_concurrent_work_orders: 5,
      is_active: true,
      notes: '',
      active_work_orders_count: 1,
      active_assignments_count: 0,
      scheduled_visits_count: 1,
      current_assignment_statuses: ['IN_PROGRESS'],
      capacity_utilization_pct: 20,
      is_over_capacity: false,
      is_eligible_for_assignment: true,
      eligibility_blockers: [],
      created_at: '2026-12-28T10:00:00Z',
      updated_at: '2026-12-28T10:00:00Z',
    },
  ],
}

const mockWorkspace: workOrdersApi.WorkOrderWorkspaceResponse = {
  kpis: {
    total_work_orders: 1,
    draft_or_ready: 0,
    assigned_or_awaiting: 0,
    accepted_or_in_progress: 1,
    completion_submitted: 0,
    completed: 0,
    overdue: 0,
    rejected_or_reassigned: 0,
    active_contractors: 1,
  },
  work_orders: [
    {
      id: 'wo-1',
      work_order_number: 'WO-2026-7A9C10',
      grievance_id: 'g-1',
      tracking_ref: 'LS-2026-CA9F0DFD',
      grievance_status: 'IN_PROGRESS',
      department_id: 'dept-1',
      department_name: 'Sanitation Department',
      jurisdiction_id: null,
      jurisdiction_name: null,
      contractor_contact_id: 'con-1',
      contractor_name: 'Nanded Sanitation Unit',
      contractor_field_team: 'Unit A',
      field_visit_schedule_id: 'sch-1',
      contractor_assignment_id: 'asg-1',
      contractor_assignment_status: 'IN_PROGRESS',
      status: 'IN_PROGRESS',
      priority: 'HIGH',
      title: 'Blocked drainage near Nanded market',
      issue_description: 'Storm drain overflowing onto road',
      location_label: 'Ward 12, Nanded',
      service_category: 'Drainage',
      required_skills: ['drainage clearance'],
      work_instructions: 'Clear blocked sump chamber',
      visit_date: '2026-12-29',
      visit_window_start: '10:00:00',
      visit_window_end: '13:00:00',
      confirmation_deadline: '2026-12-28T20:00:00Z',
      resolution_deadline: '2026-12-30T18:00:00Z',
      is_overdue: false,
      accepted_at: '2026-12-28T11:00:00Z',
      started_at: '2026-12-28T12:00:00Z',
      completion_submitted_at: null,
      completed_at: null,
      cancelled_at: null,
      reassigned_from_id: null,
      reassignment_reason: null,
      cancellation_reason: null,
      allowed_next_statuses: ['COMPLETION_SUBMITTED', 'COMPLETED', 'OVERDUE', 'CANCELLED', 'REASSIGNED'],
      history: [
        {
          id: 'h-1',
          work_order_id: 'wo-1',
          grievance_id: 'g-1',
          event_type: 'CREATED',
          from_status: null,
          to_status: 'IN_PROGRESS',
          previous_contractor_id: null,
          previous_contractor_name: null,
          new_contractor_id: 'con-1',
          new_contractor_name: 'Nanded Sanitation Unit',
          actor_user_id: 'officer-1',
          actor_role: 'officer',
          reason: 'Work order created',
          created_at: '2026-12-28T10:00:00Z',
        },
      ],
      version: 1,
      created_at: '2026-12-28T10:00:00Z',
      updated_at: '2026-12-28T12:00:00Z',
    },
  ],
  eligible_grievances: [
    {
      grievance_id: 'g-2',
      tracking_ref: 'LS-2026-NEW99',
      title: 'Collapsed culvert slab',
      status: 'ASSIGNED',
      priority: 'CRITICAL',
      department_id: 'dept-1',
      department_name: 'Sanitation Department',
      category_id: 'C003',
      category_name: 'Drainage',
      location_label: 'Station Road',
      sla_resolution_due_at: '2026-12-30T10:00:00Z',
      has_active_work_order: false,
    },
  ],
  contractors: mockDirectory.contractors,
}

describe('Group 4 WorkOrdersManagementPage', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(workOrdersApi, 'fetchWorkOrdersWorkspace').mockResolvedValue(mockWorkspace)
    vi.spyOn(workOrdersApi, 'fetchContractorDirectory').mockResolvedValue(mockDirectory)
    vi.spyOn(workOrdersApi, 'fetchContractorPerformance').mockResolvedValue({
      generated_at: '2026-12-28T12:00:00Z',
      items: [
        {
          contractor_id: 'con-1',
          contractor_name: 'Nanded Sanitation Unit',
          department_id: 'dept-1',
          department_name: 'Sanitation Department',
          field_team: 'Unit A',
          is_active: true,
          availability_status: 'AVAILABLE',
          total_assigned: 2,
          accepted_count: 2,
          rejected_count: 0,
          completed_count: 1,
          overdue_count: 0,
          reassigned_count: 0,
          average_resolution_hours: 12.5,
          on_time_completion_rate_pct: 100,
          reassignment_frequency_pct: 0,
          reliability_score: 100,
          data_status: 'SUFFICIENT_DATA',
        },
      ],
    })
  })

  it('renders work orders, supports creation & directory/performance tabs cleanly, and passes axe', async () => {
    const createSpy = vi
      .spyOn(workOrdersApi, 'createWorkOrder')
      .mockResolvedValue(mockWorkspace.work_orders[0])

    const { container } = render(<WorkOrdersManagementPage />)

    await waitFor(() => {
      expect(screen.getByText('WO-2026-7A9C10')).toBeInTheDocument()
    })

    // Check timeline toggle & create work order flow
    fireEvent.click(screen.getByText(/Activity Timeline/i))
    expect(screen.getByText('Work Order Activity Timeline')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /\+ Generate Work Order/i }))
    fireEvent.change(screen.getByLabelText(/Work Instructions/i), {
      target: { value: 'Replace damaged culvert grating and clear outlet' },
    })
    fireEvent.click(screen.getByRole('button', { name: /^Create Work Order$/i }))

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledTimes(1)
    })

    // Switch to Contractor Directory & Performance tabs
    fireEvent.click(screen.getByRole('tab', { name: /Contractor Directory/i }))
    expect(screen.getByText(/Active Workload: 1\/5/i)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('tab', { name: /Performance & Monitoring/i }))
    expect(screen.getByText('100/100')).toBeInTheDocument()

    const results = await axe.run(container)
    expect(results.violations).toHaveLength(0)
  })

  it('runs Contractor Discovery with real map + missing coordinates fallback and opens detail drawers', async () => {
    vi.spyOn(workOrdersApi, 'discoverContractors')
      .mockResolvedValueOnce({
        grievance_id: 'g-2',
        tracking_ref: 'LS-2026-NEW99',
        department_id: 'dept-1',
        department_name: 'Sanitation Department',
        jurisdiction_id: null,
        jurisdiction_name: 'Nanded',
        location_label: 'Station Road, Nanded',
        required_service_category: 'Drainage',
        required_skills: ['drainage clearance'],
        location_available: true,
        grievance_latitude: 19.1663,
        grievance_longitude: 77.3104,
        location_source: 'gps',
        location_accuracy_metres: 10,
        location_unavailable_reason: null,
        total_evaluated: 1,
        eligible_count: 1,
        recommended_contractor_id: 'con-1',
        advisory_notice: 'Intelligence is not Authority: discovery ranking is advisory only.',
        discovery_log_id: 'disc-log-1',
        unavailable_fields: [],
        evaluated_at: '2026-12-29T08:00:00Z',
        candidates: [
          {
            contractor: {
              ...mockDirectory.contractors[0],
              base_latitude: 19.1702,
              base_longitude: 77.315,
              service_radius_km: 8,
              verification_status: 'VERIFIED',
            },
            eligible: true,
            eligibility_result: 'ELIGIBLE',
            suitability_score: 92,
            distance_km: 0.65,
            distance_status: 'COMPUTED',
            skill_match: 'MATCHED',
            service_area_match: 'MATCHED',
            availability_match: 'AVAILABLE',
            workload_summary: '1/5 active (20%)',
            schedule_conflict: false,
            reliability_score: 100,
            matching_explanation: ['Matches required skill/category', '0.65 km away'],
            blocking_reasons: [],
            unavailable_fields: [],
            factors: [
              {
                factor: 'skill_category',
                status: 'MATCHED',
                detail: 'Drainage clearance matched.',
              },
            ],
          },
        ],
      })
      .mockResolvedValueOnce({
        grievance_id: 'g-2',
        tracking_ref: 'LS-2026-NEW99',
        department_id: 'dept-1',
        department_name: 'Sanitation Department',
        jurisdiction_id: null,
        jurisdiction_name: null,
        location_label: 'Location not specified',
        required_service_category: 'Drainage',
        required_skills: [],
        location_available: false,
        grievance_latitude: null,
        grievance_longitude: null,
        location_source: null,
        location_accuracy_metres: null,
        location_unavailable_reason: 'Verified grievance coordinates are unavailable.',
        total_evaluated: 1,
        eligible_count: 0,
        recommended_contractor_id: null,
        advisory_notice: 'Intelligence is not Authority.',
        discovery_log_id: 'disc-log-2',
        unavailable_fields: ['grievance_coordinates'],
        evaluated_at: '2026-12-29T08:05:00Z',
        candidates: [],
      })

    vi.spyOn(workOrdersApi, 'fetchWorkOrderEvents').mockResolvedValue({
      events: [
        {
          id: 'evt-1',
          event_type: 'contractor.assignment.created',
          work_order_id: 'wo-1',
          work_order_number: 'WO-2026-7A9C10',
          assignment_id: 'asg-1',
          grievance_id: 'g-1',
          department_id: 'dept-1',
          contractor_contact_id: 'con-1',
          correlation_id: 'corr-wo-1',
          idempotency_key: 'idem-1',
          delivery_status: 'SENT',
          contractor_response: null,
          payload: {},
          occurred_at: '2026-12-28T10:05:00Z',
        },
      ],
    })

    vi.spyOn(workOrdersApi, 'fetchContractorDetail').mockResolvedValue({
      contractor: mockDirectory.contractors[0],
      performance: null,
      recent_work_orders: [],
    })

    render(<WorkOrdersManagementPage />)
    await waitFor(() => {
      expect(screen.getByText('WO-2026-7A9C10')).toBeInTheDocument()
    })

    // Work Order Details & Events drawer
    fireEvent.click(screen.getByRole('button', { name: /Details & Events/i }))
    expect(await screen.findByText('contractor.assignment.created')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /^Close$/i }))

    // Discovery & Map tab with coordinates
    fireEvent.click(screen.getByRole('tab', { name: /Discovery & Map/i }))
    fireEvent.click(screen.getByRole('button', { name: /Run Discovery/i }))
    expect(await screen.findByTestId('discovery-leaflet-map')).toBeInTheDocument()
    expect(screen.getAllByText(/0\.65 km/).length).toBeGreaterThanOrEqual(1)

    // Discovery fallback when coordinates missing
    fireEvent.click(screen.getByRole('button', { name: /Run Discovery/i }))
    expect(await screen.findByText(/Map Unavailable:/i)).toBeInTheDocument()

    // Contractor Profile & History drawer
    fireEvent.click(screen.getByRole('tab', { name: /Contractor Directory/i }))
    fireEvent.click(screen.getByRole('button', { name: /Profile & History/i }))
    expect(await screen.findByText(/Insufficient historical outcomes/i)).toBeInTheDocument()
  })
})
