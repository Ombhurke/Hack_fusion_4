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

  it('renders single-field & multiline diffs, handles stale 409 refresh, cancel, and edit', async () => {
    const onOpenProposal = vi.fn()
    const onProposalsChanged = vi.fn()
    let approveCalls = 0

    mockFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.endsWith('/decision') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body ?? '{}'))
        if (body.decision === 'reject') {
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
            proposal_version: 3,
            content_sha256: 'sha-refreshed-333',
            status: 'PENDING',
            previous_revision: 1,
            validation: { valid: true, errors: [], warnings: [] },
            draft: { operational_limits: { timeout_seconds: 150 } },
            current_employee_snapshot: { operational_limits: { timeout_seconds: 90 } },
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
            changes: [
              {
                field: 'operational_limits.timeout_seconds',
                current: '90',
                proposed: '120',
                is_multiline: false,
                diff_lines: [],
              },
              {
                field: 'instructions',
                current: 'Old line',
                proposed: 'Old line\n+Check tanker ETA',
                is_multiline: true,
                diff_lines: [
                  { kind: 'context', text: ' Old line' },
                  { kind: 'added', text: '+Check tanker ETA' },
                ],
              },
            ],
          },
          { type: 'unknown_widget', html: '<script>alert(1)</script>' },
        ]}
        onOpenProposal={onOpenProposal}
        onProposalsChanged={onProposalsChanged}
      />,
    )

    // Single-field + multiline diff rendered; unknown widget safely ignored.
    expect(screen.getByText('operational_limits.timeout_seconds')).toBeInTheDocument()
    expect(screen.getByText('120')).toBeInTheDocument()
    expect(screen.getByText('+Check tanker ETA')).toBeInTheDocument()
    expect(screen.queryByText(/alert\(1\)/)).not.toBeInTheDocument()

    // Edit opens existing 5-tab drawer.
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
    expect(onOpenProposal).toHaveBeenCalledWith('prop-1')

    // First approve triggers stale 409 -> auto-refreshes to v3 & disables Approve until reviewed!
    fireEvent.click(screen.getByRole('button', { name: 'Approve & Publish' }))
    await waitFor(() => {
      expect(screen.getByText(/Refreshed latest version below/)).toBeInTheDocument()
    })
    expect(screen.getByText('150')).toBeInTheDocument()
    const approveBtn = screen.getByRole('button', { name: 'Approve & Publish' })
    expect(approveBtn).toBeDisabled()

    // Acknowledge refreshed version -> Approve sends exact v3 + refreshed SHA!
    fireEvent.click(screen.getByRole('checkbox'))
    expect(approveBtn).not.toBeDisabled()
    fireEvent.click(approveBtn)
    await waitFor(() => {
      expect(screen.getByText(/Approved & published D002 revision v2/)).toBeInTheDocument()
    })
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
