import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ManagerUiBlocks } from './ManagerUiBlocks'

const mockFetch = vi.fn()
vi.mock('../sharedAuthFetch', () => ({
  featureAuthFetch: (...args: unknown[]) => mockFetch(...args),
}))

describe('ManagerUiBlocks', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  it('rebuilds FULL diff from server on stale 409, gates approve & cancel until re-reviewed, and sends exact fences', async () => {
    const onOpenProposal = vi.fn()
    const onProposalsChanged = vi.fn()
    let approveCalls = 0
    let cancelCalls = 0

    mockFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.endsWith('/decision') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body ?? '{}'))
        if (body.decision === 'reject') {
          cancelCalls += 1
          expect(body.expected_proposal_version).toBe(3)
          expect(body.expected_content_sha256).toBe('sha-refreshed-333')
          return new Response(JSON.stringify({ status: 'REJECTED' }), { status: 200 })
        }
        approveCalls += 1
        if (approveCalls === 1) {
          return new Response(
            JSON.stringify({ detail: 'PROPOSAL_VERSION_CONFLICT: expected v2, current is v3.' }),
            { status: 409 },
          )
        }
        expect(body.expected_proposal_version).toBe(3)
        expect(body.expected_content_sha256).toBe('sha-refreshed-333')
        return new Response(JSON.stringify({ status: 'APPROVED', published_revision: 2 }), {
          status: 200,
        })
      }
      if (path.endsWith('/onboarding/proposals/prop-1')) {
        return new Response(
          JSON.stringify({
            config_diff_card: {
              type: 'config_diff_card',
              proposal_id: 'prop-1',
              department_id: 'dept-d002',
              source_department_id: 'D002',
              department_name: 'Water Supply Department',
              action: 'DIFF',
              status: 'PENDING',
              current_published_revision: 1,
              base_draft_version: 1,
              proposal_version: 3,
              content_sha256: 'sha-refreshed-333',
              validation_valid: true,
              validation_errors: [],
              validation_warnings: [],
              manual_edited: true,
              preserved_fields_count: 8,
              live_employee_untouched: true,
              changes: [
                {
                  field: 'model_name',
                  current: 'gemini-2.5-flash',
                  proposed: 'gemini-2.5-pro',
                  is_multiline: false,
                  diff_lines: [],
                },
                {
                  field: 'operational_limits.timeout_seconds',
                  current: '90',
                  proposed: '150',
                  is_multiline: false,
                  diff_lines: [],
                },
              ],
            },
          }),
          { status: 200 },
        )
      }
      return new Response(JSON.stringify({}), { status: 200 })
    })

    render(
      <ManagerUiBlocks
        blocks={[
          {
            type: 'config_diff_card',
            proposal_id: 'prop-1',
            department_id: 'dept-d002',
            source_department_id: 'D002',
            department_name: 'Water Supply Department',
            action: 'DIFF',
            status: 'PENDING',
            current_published_revision: 1,
            base_draft_version: 1,
            proposal_version: 2,
            content_sha256: 'sha-initial-222',
            validation_valid: true,
            validation_errors: [],
            validation_warnings: [],
            manual_edited: true,
            preserved_fields_count: 9,
            live_employee_untouched: true,
            is_latest: true,
            historical_only: false,
            changes: [
              {
                field: 'operational_limits.timeout_seconds',
                current: '90',
                proposed: '120',
                is_multiline: false,
                diff_lines: [],
              },
            ],
          },
          {
            type: 'config_diff_card',
            proposal_id: 'prop-old',
            department_id: 'dept-d002',
            source_department_id: 'D002',
            department_name: 'Water Supply Department',
            action: 'DIFF',
            status: 'PENDING',
            current_published_revision: 1,
            base_draft_version: 1,
            proposal_version: 1,
            content_sha256: 'sha-old-111',
            validation_valid: true,
            validation_errors: [],
            validation_warnings: [],
            manual_edited: false,
            preserved_fields_count: 9,
            live_employee_untouched: true,
            is_latest: false,
            historical_only: true,
            superseded_by_version: 3,
            changes: [],
          },
          { type: 'unknown_widget', html: '<script>alert(1)</script>' },
        ]}
        onOpenProposal={onOpenProposal}
        onProposalsChanged={onProposalsChanged}
      />,
    )

    // Historical card clearly marked read-only with NO Approve/Cancel buttons.
    expect(screen.getByText('Historical (v3 newer)')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Approve & Publish' })).toHaveLength(1)
    expect(screen.getAllByRole('button', { name: 'Cancel' })).toHaveLength(1)
    expect(screen.queryByText(/alert\(1\)/)).not.toBeInTheDocument()

    // First approve triggers stale 409 -> FULL server diff replaces card (adds NEW `model_name` field!)
    // and disables BOTH Approve & Publish AND Cancel until re-reviewed!
    fireEvent.click(screen.getByRole('button', { name: 'Approve & Publish' }))
    await waitFor(() => {
      expect(screen.getByText(/Refreshed latest version below/)).toBeInTheDocument()
    })
    expect(screen.getByText('model_name')).toBeInTheDocument()
    expect(screen.getByText('gemini-2.5-pro')).toBeInTheDocument()
    expect(screen.getByText('150')).toBeInTheDocument()
    const approveBtn = screen.getByRole('button', { name: 'Approve & Publish' })
    const cancelBtn = screen.getByRole('button', { name: 'Cancel' })
    expect(approveBtn).toBeDisabled()
    expect(cancelBtn).toBeDisabled()

    // Acknowledge refreshed version -> Cancel sends exact v3 + refreshed SHA!
    fireEvent.click(screen.getByRole('checkbox'))
    expect(approveBtn).not.toBeDisabled()
    expect(cancelBtn).not.toBeDisabled()
    fireEvent.click(cancelBtn)
    await waitFor(() => {
      expect(screen.getByText(/Proposal cancelled/)).toBeInTheDocument()
    })
    expect(cancelCalls).toBe(1)
  })

  it('renders empty chart state and structured error reports cleanly', () => {
    render(
      <ManagerUiBlocks
        blocks={[
          {
            type: 'bar_chart',
            title: 'Workflow jobs by status',
            series: [],
            empty_reason: 'No workflow jobs returned for this query.',
          },
          {
            type: 'error_report',
            error_code: 'PROVIDER_TIMEOUT',
            title: 'Model provider call failed',
            detail: 'Timed out safely.',
            source: 'provider:google_gemini',
            recoverable: true,
          },
        ]}
        onOpenProposal={vi.fn()}
        onProposalsChanged={vi.fn()}
      />,
    )

    expect(screen.getByText('No workflow jobs returned for this query.')).toBeInTheDocument()
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('PROVIDER_TIMEOUT')
    expect(screen.getByRole('alert')).toHaveTextContent('Timed out safely.')
  })

  it('renders workforce_table, case_timeline, and blocked/fenced recovery_proposal_card cleanly', async () => {
    const onInspectDepartment = vi.fn()
    const onProposalsChanged = vi.fn()
    mockFetch.mockImplementationOnce(
      async () =>
        new Response(
          JSON.stringify({ detail: 'STALE_TARGET: Case version changed (2 -> 3).' }),
          { status: 409 },
        ),
    )

    render(
      <ManagerUiBlocks
        blocks={[
          {
            type: 'workforce_table',
            title: 'Department AI workforce',
            total: 2,
            active_leases: 0,
            heartbeat_status: 'missing',
            latest_heartbeat_at: null,
            rows: [
              {
                department_id: 'dept-d002',
                source_department_id: 'D002',
                department_name: 'Water Supply',
                employee_status: 'active',
                published_revision: 1,
                workforce_state: 'waiting',
                open_grievances: 6,
                resolved_or_closed_grievances: 0,
                completed_jobs: 16,
                pending_jobs: 0,
                failed_jobs: 0,
                dead_letter_jobs: 0,
                waiting_threads: 6,
                pending_approvals: 0,
                open_work_orders: 0,
                error_codes: [],
                completed_jobs_with_open_cases: true,
              },
              {
                department_id: 'dept-d022',
                source_department_id: 'D022',
                department_name: 'Public Health',
                employee_status: 'unconfigured',
                workforce_state: 'failed',
                open_grievances: 1,
                resolved_or_closed_grievances: 0,
                completed_jobs: 1,
                pending_jobs: 0,
                failed_jobs: 0,
                dead_letter_jobs: 1,
                waiting_threads: 0,
                pending_approvals: 0,
                open_work_orders: 0,
                error_codes: ['V4_EMPLOYEE_NOT_PUBLISHED'],
                completed_jobs_with_open_cases: false,
              },
            ],
          },
          {
            type: 'case_timeline',
            tracking_ref: 'LS-2026-5683925B',
            department_code: 'D022',
            case_status: 'TRIAGE_PENDING',
            case_version: 2,
            priority: 'HIGH',
            thread_status: 'DEAD_LETTER',
            epoch: 1,
            checkpoint_cursor: 'intake_submitted',
            active_leases: 0,
            heartbeat_status: 'missing',
            blocker_code: 'V4_EMPLOYEE_NOT_PUBLISHED',
            blocker_detail: 'D022 has no published AI employee.',
            next_permitted_action: 'Review and publish D022 AI employee first.',
            waits: [
              {
                wait_kind: 'EVENT',
                resume_event_kind: 'OFFICER_WORK_ORDER_APPROVAL',
                status: 'WAITING',
              },
            ],
            tool_steps: [
              { tool_name: 'a03_sla_check', status: 'SUCCEEDED', duration_ms: 42 },
            ],
            source_refs: ['app.v4_workflow_threads:t-1'],
          },
          {
            type: 'recovery_proposal_card',
            proposal_id: 'rec-blocked',
            operation: 'RETRY_JOB',
            status: 'BLOCKED',
            content_sha256: 'hash-blocked-111',
            permissible: false,
            blocked_reason: 'EMPLOYEE_STILL_UNPUBLISHED',
            target_label: 'LS-2026-5683925B (job j-1)',
            case_version: 2,
            impact_summary: 'Blocked until D022 is published.',
            reason: 'Retry D022',
            approval_endpoint: '/officer/operations/manager/recovery-proposals/rec-blocked/decision',
            executed: false,
            worker_started: false,
          },
          {
            type: 'recovery_proposal_card',
            proposal_id: 'rec-pending',
            operation: 'RETRY_JOB',
            status: 'PENDING',
            content_sha256: 'hash-pending-222',
            permissible: true,
            target_label: 'LS-2026-2E923ED8 (job j-2)',
            case_version: 2,
            impact_summary: 'Queues retry; worker remains stopped.',
            reason: 'Transient retry',
            approval_endpoint: '/officer/operations/manager/recovery-proposals/rec-pending/decision',
            executed: false,
            worker_started: false,
          },
        ]}
        onOpenProposal={vi.fn()}
        onProposalsChanged={onProposalsChanged}
        onInspectDepartment={onInspectDepartment}
      />,
    )

    expect(screen.getByTestId('workforce-table')).toHaveTextContent('Worker heartbeat is not fresh')
    expect(screen.getByTestId('workforce-table')).toHaveTextContent('Not resolved')
    expect(screen.getByTestId('workforce-table')).toHaveTextContent('V4_EMPLOYEE_NOT_PUBLISHED')

    expect(screen.getByTestId('case-timeline')).toHaveTextContent('LS-2026-5683925B')
    expect(screen.getByTestId('case-timeline')).toHaveTextContent('Epoch 1')
    expect(screen.getByTestId('case-timeline')).toHaveTextContent('OFFICER_WORK_ORDER_APPROVAL')
    fireEvent.click(screen.getByRole('button', { name: /Tool steps \(1\)/ }))
    expect(screen.getByTestId('case-timeline')).toHaveTextContent('a03_sla_check')

    // Blocked recovery proposal disables Approve & Execute and displays reason.
    const approveButtons = screen.getAllByRole('button', { name: 'Approve & Execute' })
    expect(approveButtons[0]).toBeDisabled()
    expect(screen.getByText(/EMPLOYEE_STILL_UNPUBLISHED/)).toBeInTheDocument()

    // Stale 409 locks buttons and displays honest conflict notice (no false success).
    expect(approveButtons[1]).not.toBeDisabled()
    fireEvent.click(approveButtons[1])
    await waitFor(() => {
      expect(screen.getByText(/STALE_TARGET/)).toBeInTheDocument()
    })
    expect(approveButtons[1]).toBeDisabled()
  })

  it('labels pre-fix policy_comparison cards as Historical / unverified and keeps BLOCKED recovery dismissible', () => {
    render(
      <ManagerUiBlocks
        blocks={[
          {
            type: 'policy_comparison',
            title: 'Effective policy: C001 (Mudkhed)',
            left_label: 'Master policy',
            right_label: 'Effective (Mudkhed)',
            rows: [
              { attribute: 'Department', left_value: 'D001', right_value: 'D001', changed: true },
              { attribute: 'SLA days', left_value: '2', right_value: '2', changed: true },
              { attribute: 'Requires human review', left_value: 'inherited', right_value: 'Yes', changed: true },
            ],
          },
          {
            type: 'recovery_proposal_card',
            proposal_id: 'rec-blocked-dismiss',
            operation: 'RETRY_JOB',
            status: 'BLOCKED',
            content_sha256: 'hash-blk-999',
            permissible: false,
            blocked_reason: 'EMPLOYEE_STILL_UNPUBLISHED',
            target_label: 'LS-2026-5683925B',
            impact_summary: 'Blocked until D022 is published.',
            reason: 'Blocked retry',
            approval_endpoint: '/officer/operations/manager/recovery-proposals/rec-blocked-dismiss/decision',
            executed: false,
            worker_started: false,
          },
        ]}
        onOpenProposal={vi.fn()}
        onProposalsChanged={vi.fn()}
      />,
    )

    const pCard = screen.getByTestId('policy-comparison-card')
    expect(pCard).toHaveTextContent('Historical / unverified')
    expect(pCard).toHaveTextContent('unavailable (historical)')
    expect(pCard).not.toHaveTextContent('inherited')

    // BLOCKED recovery proposal cannot execute, but Cancel stays enabled for dismissal.
    expect(screen.getByRole('button', { name: 'Approve & Execute' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Cancel' })).not.toBeDisabled()
  })
})
