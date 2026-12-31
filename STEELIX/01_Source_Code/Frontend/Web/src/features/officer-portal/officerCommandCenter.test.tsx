import React from 'react'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { OfficerCommandCenterPage } from './OfficerCommandCenterPage'
import { OfficerReviewDecisionBar } from './OfficerReviewDecisionBar'
import { OfficerSchedulingPanel } from './OfficerSchedulingPanel'
import { PriorityIntelligenceCard } from './PriorityIntelligenceCard'
import {
  formatOfficerWelcomeMessage,
  OFFICER_WELCOME_TEMPLATES,
} from './officerWelcome'
import { LokSunoApiError } from '../../services/loksunoApi'
import * as authService from '../../services/authService'
import * as statusTransitionsApi from '../status-transitions/api'
import * as group2Api from './group2Api'

vi.mock('../../services/authService', async (importOriginal) => {
  const actual = await importOriginal<typeof authService>()
  return {
    ...actual,
    processAuthCallbackAndRestoreSession: vi.fn(async () => ({
      session: {
        isAuthenticated: true,
        userId: 'off-1',
        email: 'officer@nanded.gov.in',
        accessToken: 'tok',
      },
      callbackOutcome: 'none' as const,
    })),
    subscribeCitizenAuthState: vi.fn(() => () => {}),
  }
})

vi.mock('../assignments/api', () => ({
  fetchDepartmentStaff: vi.fn(async () => ({ staff: [] })),
}))

vi.mock('../department-ai/fieldworkApi', () => ({
  fetchActiveFieldContacts: vi.fn(async () => [
    {
      id: 'con-1',
      document_id: 'doc-1',
      document_version_id: 'ver-1',
      department_id: 'dept-1',
      sheet_name: 'Sheet1',
      row_number: 1,
      full_name: 'Ramesh Contractor',
      email: 'ramesh@field.example',
      email_valid: true,
      designation: 'Junior Engineer',
      field_team: 'Water Repair Alpha',
      responsibilities: null,
      jurisdiction_label: null,
      zone_or_ward: null,
      validation_issues: [],
      is_active: true,
    },
  ]),
}))

const Wrap: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <AccessibilityProvider>
    <LocaleProvider>{children}</LocaleProvider>
  </AccessibilityProvider>
)

describe('Group 2 Officer Command Center UI', () => {
  beforeEach(() => {
    window.localStorage.clear()
    window.sessionStorage.clear()
    vi.restoreAllMocks()
  })

  it('renders live command center metrics and handles API error retry cleanly', async () => {
    const spy = vi
      .spyOn(group2Api, 'fetchOfficerCommandCenter')
      .mockRejectedValueOnce(new Error('Network unavailable'))
      .mockResolvedValueOnce({
        actor_user_id: 'off-1',
        primary_role: 'officer',
        selected_department_id: null,
        permitted_departments: [],
        metrics: {
          total_assigned: 5,
          total_in_scope: 14,
          newly_received: 3,
          pending_review: 4,
          high_priority: 2,
          critical_public_safety: 1,
          in_progress: 4,
          overdue: 2,
          resolved: 3,
          awaiting_verification: 1,
        },
        department_workload: [
          {
            department_id: 'dept-1',
            department_name: 'Water Supply Department',
            total_count: 14,
            active_count: 11,
            overdue_count: 2,
            critical_high_count: 3,
            unassigned_count: 3,
            resolved_count: 3,
          },
        ],
        sla_overview: {
          on_track: 7,
          due_soon_24h: 2,
          overdue: 2,
          critical_ack_overdue: 1,
          no_sla: 0,
          escalations_open: 2,
          on_track_pct: 81.8,
        },
        priority_distribution: [
          { priority: 'CRITICAL', total_count: 1, active_count: 1 },
          { priority: 'HIGH', total_count: 3, active_count: 2 },
        ],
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

    render(<OfficerCommandCenterPage />)

    await waitFor(() => {
      expect(screen.getByText('Network unavailable')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    await waitFor(() => {
      expect(screen.getByText('Water Supply Department')).toBeInTheDocument()
      expect(screen.getByText('81.8% Within SLA')).toBeInTheDocument()
      expect(screen.getByText('Total Assigned to You')).toBeInTheDocument()
    })
    expect(spy).toHaveBeenCalledTimes(2)
  })

  it('displays priority intelligence separation, unavailable disclosure, and override rationale check', async () => {
    vi.spyOn(group2Api, 'fetchPriorityIntelligence').mockResolvedValue({
      grievance_id: 'gid-1',
      tracking_ref: 'LS-2026-P1',
      original_priority: 'LOW',
      recommended_priority: 'CRITICAL',
      recommendation_reason: 'Recommended CRITICAL due to Public Safety Hazard Cues.',
      is_elevation_recommended: true,
      total_score: 85,
      contributing_factors: [
        {
          factor_key: 'public_safety_hazard',
          label: 'Public Safety Hazard Cues',
          signal_level: 'CRITICAL',
          score_delta: 25,
          observed_value: 'live wire',
          verified_source: 'app.grievances',
          available: true,
        },
      ],
      nearby_verified_assets: [],
      data_availability: {
        coordinates_available: false,
        verified_public_assets_available: false,
        affected_people_available: false,
        recurrence_count_30d: 1,
        unavailable_reasons: ['Verified public-safety asset registry has no seeded entries.'],
      },
      decision_history: [],
      advisory_disclaimer: 'Advisory only.',
    })
    const submitSpy = vi.spyOn(group2Api, 'submitPriorityDecision').mockResolvedValue({
      decision_id: 'dec-1',
      updated_priority: 'HIGH',
    })

    render(
      <Wrap>
        <PriorityIntelligenceCard grievanceRefOrId="LS-2026-P1" caseVersion={1} />
      </Wrap>,
    )

    await waitFor(() => {
      expect(screen.getByText('Priority')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Change priority' })).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: 'Change priority' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save priority' }))
    expect(screen.getByText(/at least 5 characters/i)).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText(/Your reason/i), {
      target: { value: 'Confirmed live wire hazard in ward 4 inspection.' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save priority' }))

    await waitFor(() => {
      expect(submitSpy).toHaveBeenCalledTimes(1)
    })
  })

  it('enforces mandatory rejection rationale in review decision bar', async () => {
    const rejSpy = vi.spyOn(group2Api, 'rejectInvalidGrievance').mockResolvedValue({
      grievance_id: 'gid-1',
      tracking_ref: 'LS-2026-R1',
      action: 'REJECTED_INVALID',
      canonical_status: 'CLOSED',
      status_label: 'Closed',
      department_id: 'dept-1',
      department_name: 'Water Supply',
      category_id: 'C002',
      version: 2,
      audit_event_id: 'aud-1',
      updated_at: new Date().toISOString(),
    })

    render(
      <Wrap>
        <OfficerReviewDecisionBar
          grievanceRefOrId="LS-2026-R1"
          canonicalStatus="TRIAGE_PENDING"
          departmentId="dept-1"
        />
      </Wrap>,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Reject' }))
    fireEvent.change(screen.getByLabelText(/Reason for rejecting/i), {
      target: { value: 'short' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    expect(screen.getByText(/at least 10 characters/i)).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText(/Reason for rejecting/i), {
      target: { value: 'Duplicate of resolved grievance LS-2026-0001 verified in log.' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))

    await waitFor(() => {
      expect(rejSpy).toHaveBeenCalledTimes(1)
    })
  })

  it('renders honest contractor response status Not yet contacted on scheduled visits', async () => {
    vi.spyOn(group2Api, 'fetchScheduleWorkspace').mockResolvedValue({
      start_date: '2026-12-28',
      end_date: '2027-01-18',
      schedules: [
        {
          id: 'sched-1',
          grievance_id: 'gid-1',
          tracking_ref: 'LS-2026-S1',
          grievance_title: 'Valve repair',
          department_id: 'dept-1',
          department_name: 'Water Supply',
          scheduled_date: '2026-12-30',
          time_window_start: '10:00:00',
          time_window_end: '12:00:00',
          assigned_officer_id: null,
          assigned_officer_label: null,
          contractor_contact_id: 'con-1',
          contractor_name: 'Ramesh Contractor',
          contractor_field_team: 'Water Repair Alpha',
          contractor_email: 'ramesh@field.example',
          contractor_whatsapp: null,
          field_work_task_id: null,
          contractor_response_status: 'NOT_CONTACTED',
          contractor_response_label: 'Not yet contacted',
          contractor_response_note: 'No outbound dispatch confirmed yet.',
          schedule_status: 'SCHEDULED',
          reschedule_count: 0,
          reschedule_reason: null,
          notes: '',
          has_conflict: false,
          conflicts: [],
          history: [],
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        },
      ],
      pending_field_work: [],
      total_conflicts: 0,
      contractor_availability_note: 'Honest contractor status.',
    })

    render(
      <Wrap>
        <OfficerSchedulingPanel departmentId="dept-1" defaultTrackingRef="LS-2026-S1" />
      </Wrap>,
    )

    await waitFor(() => {
      expect(screen.getByText('Contractor: Not yet contacted')).toBeInTheDocument()
      expect(screen.getByText('LS-2026-S1')).toBeInTheDocument()
    })
  })

  it('hides department dropdown for single-department officer, removes top nav buttons, shows Inbox in sidebar, and replaces 3-line header with rotating welcome', async () => {
    vi.spyOn(group2Api, 'fetchOfficerCommandCenter').mockResolvedValue({
      actor_user_id: 'off-1',
      actor_display_name: 'Krishna Khond',
      primary_role: 'officer',
      selected_department_id: null,
      permitted_departments: [
        {
          assignment_id: 'assign-1',
          role: 'officer',
          department_id: 'dept-1',
          department_code: 'WATER',
          department_name: 'Water Supply Department',
          jurisdiction_id: 'jur-1',
          jurisdiction_name: 'Nagpur Urban',
          is_active: true,
        },
      ],
      metrics: {
        total_assigned: 2,
        total_in_scope: 4,
        newly_received: 1,
        pending_review: 1,
        high_priority: 1,
        critical_public_safety: 0,
        in_progress: 1,
        overdue: 0,
        resolved: 1,
        awaiting_verification: 0,
      },
      department_workload: [],
      sla_overview: {
        on_track: 3,
        due_soon_24h: 0,
        overdue: 0,
        critical_ack_overdue: 0,
        no_sla: 1,
        escalations_open: 0,
        on_track_pct: 100,
      },
      priority_distribution: [],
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

    render(<OfficerCommandCenterPage />)

    await waitFor(() => {
      expect(screen.getByText('Water Supply Department (Nagpur Urban)')).toBeInTheDocument()
      expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(/Krishna Khond/)
    })

    expect(screen.queryByLabelText(/Department Scope:/i)).not.toBeInTheDocument()
    expect(screen.queryByText('LOKSUNO / OFFICER / COMMAND CENTER')).not.toBeInTheDocument()
    expect(screen.queryByText(/^Officer Command Center$/)).not.toBeInTheDocument()
    expect(
      screen.queryByText(/Live operational overview of assigned grievances/i),
    ).not.toBeInTheDocument()

    expect(screen.queryByRole('button', { name: 'Open Command Queue' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Review Inbox' })).not.toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: 'Inbox' }).length).toBeGreaterThan(0)
  })

  it('cycles across officer welcome templates cleanly on new logins while keeping the same login stable', () => {
    const seen = new Set<string>()
    for (let i = 0; i < OFFICER_WELCOME_TEMPLATES.length; i += 1) {
      const msg = formatOfficerWelcomeMessage({
        userId: 'off-rotate',
        actorDisplayName: 'Krishna',
        lastSignInAt: `2026-12-29T10:0${i}:00Z`,
      })
      seen.add(msg)
      // Same login timestamp stays identical on re-render / navigation
      const repeatMsg = formatOfficerWelcomeMessage({
        userId: 'off-rotate',
        actorDisplayName: 'Krishna',
        lastSignInAt: `2026-12-29T10:0${i}:00Z`,
      })
      expect(repeatMsg).toBe(msg)
    }
    expect(seen.size).toBe(OFFICER_WELCOME_TEMPLATES.length)
  })

  it('renders bounded custom dropdowns for Grievance Ref and Contractor without parenthetical duplication', async () => {
    vi.spyOn(group2Api, 'fetchScheduleWorkspace').mockResolvedValue({
      start_date: '2026-12-28',
      end_date: '2027-01-18',
      schedules: [],
      pending_field_work: [
        {
          grievance_id: 'gid-1',
          tracking_ref: 'LS-2026-AA5ED954',
          title: 'Water pipeline leakage in Mahal ward',
          department_id: 'dept-1',
          department_name: 'Water Supply Department',
          assigned_officer_id: null,
          canonical_status: 'TRIAGE_PENDING',
          priority: 'HIGH',
          sla_due_at: null,
        },
      ],
      total_conflicts: 0,
      contractor_availability_note: 'Available',
    })

    render(
      <Wrap>
        <OfficerSchedulingPanel departmentId="dept-1" />
      </Wrap>,
    )

    const refTrigger = await screen.findByRole('combobox', { name: /Grievance Ref/i })
    expect(refTrigger).toHaveTextContent('LS-2026-AA5ED954 — Water pipeline leakage in Mahal ward')

    const contractorTrigger = screen.getByRole('combobox', { name: /Contractor \/ Field Contact/i })
    fireEvent.click(contractorTrigger)
    const option = await screen.findByRole('option', {
      name: /Ramesh Contractor — Water Repair Alpha/i,
    })
    fireEvent.click(option)
    expect(contractorTrigger).toHaveTextContent('Ramesh Contractor — Water Repair Alpha')
  })

  it('retries Accept once when background v4 triage bumps SUBMITTED v1 to TRIAGE_PENDING v2', async () => {
    const allowedSpy = vi
      .spyOn(statusTransitionsApi, 'fetchAllowedTransitions')
      .mockResolvedValue({
        grievance_id: 'gid-1',
        tracking_ref: 'LS-2026-104F9E45',
        current_status: 'TRIAGE_PENDING',
        current_label: 'Under Review',
        version: 2,
        auto_resolution_allowed: false,
        allowed_transitions: [
          { to_status: 'NEEDS_CLARIFICATION', label: 'Needs Clarification', requires_reason: true },
          { to_status: 'ASSIGNED', label: 'Assigned', requires_reason: false },
        ],
      })
    const commitSpy = vi
      .spyOn(statusTransitionsApi, 'commitStatusTransition')
      .mockRejectedValueOnce(new LokSunoApiError(409, 'Version conflict: expected 1, current is 2.'))
      .mockResolvedValueOnce({
        grievance_id: 'gid-1',
        tracking_ref: 'LS-2026-104F9E45',
        from_status: 'TRIAGE_PENDING',
        to_status: 'ASSIGNED',
        status_label: 'Assigned',
        version: 3,
        status_history_id: 'h-1',
        resolved_at: null,
        closed_at: null,
        updated_at: new Date().toISOString(),
      })
    const onCommitted = vi.fn()

    render(
      <Wrap>
        <OfficerReviewDecisionBar
          grievanceRefOrId="LS-2026-104F9E45"
          canonicalStatus="SUBMITTED"
          departmentId="dept-1"
          caseVersion={1}
          variant="footer"
          onDecisionCommitted={onCommitted}
        />
      </Wrap>,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Accept for Processing' }))
    fireEvent.change(screen.getByLabelText(/Note \(optional\)/i), {
      target: { value: 'working' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))

    await waitFor(() => {
      expect(onCommitted).toHaveBeenCalledTimes(1)
    })
    expect(allowedSpy).toHaveBeenCalled()
    expect(commitSpy).toHaveBeenCalledTimes(2)
    expect(commitSpy).toHaveBeenNthCalledWith(
      2,
      'LS-2026-104F9E45',
      expect.objectContaining({
        to_status: 'ASSIGNED',
        reason_code: 'OFFICER_ACCEPTED_FOR_PROCESSING',
        safe_note: 'working',
        expected_version: 2,
      }),
    )
    expect(screen.getByText(/Grievance accepted and moved to ASSIGNED/i)).toBeInTheDocument()
  })

  it('does not auto-retry Accept when another officer concurrently changed the status to ASSIGNED', async () => {
    vi.spyOn(statusTransitionsApi, 'fetchAllowedTransitions').mockResolvedValue({
      grievance_id: 'gid-1',
      tracking_ref: 'LS-2026-CONC-1',
      current_status: 'ASSIGNED',
      current_label: 'Assigned',
      version: 2,
      auto_resolution_allowed: false,
      allowed_transitions: [
        { to_status: 'IN_PROGRESS', label: 'In Progress', requires_reason: false },
      ],
    })
    const commitSpy = vi
      .spyOn(statusTransitionsApi, 'commitStatusTransition')
      .mockRejectedValueOnce(new LokSunoApiError(409, 'Version conflict: expected 1, current is 2.'))
    const onConflict = vi.fn()

    render(
      <Wrap>
        <OfficerReviewDecisionBar
          grievanceRefOrId="LS-2026-CONC-1"
          canonicalStatus="SUBMITTED"
          departmentId="dept-1"
          caseVersion={1}
          variant="footer"
          onConflictRefreshed={onConflict}
        />
      </Wrap>,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Accept for Processing' }))
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))

    await waitFor(() => {
      expect(
        screen.getByText(/Case updated concurrently \(now Assigned, v2\)/i),
      ).toBeInTheDocument()
    })
    expect(commitSpy).toHaveBeenCalledTimes(1)
    expect(onConflict).toHaveBeenCalledTimes(1)
  })

  it('does not auto-retry Reject on 409 and updates expected_version for the next click', async () => {
    vi.spyOn(statusTransitionsApi, 'fetchAllowedTransitions').mockResolvedValue({
      grievance_id: 'gid-1',
      tracking_ref: 'LS-2026-REJ-409',
      current_status: 'TRIAGE_PENDING',
      current_label: 'Under Review',
      version: 2,
      auto_resolution_allowed: false,
      allowed_transitions: [
        { to_status: 'ASSIGNED', label: 'Assigned', requires_reason: false },
      ],
    })
    const rejSpy = vi
      .spyOn(group2Api, 'rejectInvalidGrievance')
      .mockRejectedValueOnce(new LokSunoApiError(409, 'Version conflict: expected 1, current is 2.'))
      .mockResolvedValueOnce({
        grievance_id: 'gid-1',
        tracking_ref: 'LS-2026-REJ-409',
        action: 'REJECTED_INVALID',
        canonical_status: 'CLOSED',
        status_label: 'Closed',
        department_id: 'dept-1',
        department_name: 'Water Supply',
        category_id: 'C002',
        version: 3,
        audit_event_id: 'aud-1',
        updated_at: new Date().toISOString(),
      })
    const onConflict = vi.fn()
    const onCommitted = vi.fn()

    render(
      <Wrap>
        <OfficerReviewDecisionBar
          grievanceRefOrId="LS-2026-REJ-409"
          canonicalStatus="SUBMITTED"
          departmentId="dept-1"
          caseVersion={1}
          onConflictRefreshed={onConflict}
          onDecisionCommitted={onCommitted}
        />
      </Wrap>,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Reject' }))
    fireEvent.change(screen.getByLabelText(/Reason for rejecting/i), {
      target: { value: 'Duplicate of existing complaint already resolved.' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))

    await waitFor(() => {
      expect(
        screen.getByText(/Case updated concurrently \(now Under Review, v2\)/i),
      ).toBeInTheDocument()
    })
    expect(rejSpy).toHaveBeenCalledTimes(1)
    expect(onConflict).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    await waitFor(() => {
      expect(onCommitted).toHaveBeenCalledTimes(1)
    })
    expect(rejSpy).toHaveBeenNthCalledWith(
      2,
      'LS-2026-REJ-409',
      expect.objectContaining({ expected_version: 2 }),
    )
  })
})
