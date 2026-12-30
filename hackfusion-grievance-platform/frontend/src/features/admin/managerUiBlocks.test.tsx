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
})
