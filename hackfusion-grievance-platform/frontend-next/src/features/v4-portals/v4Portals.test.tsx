import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CitizenConsultationCard } from '../v4-consultation'
import { V4CaseWorkspaceHost } from './V4RolePortalsWorkspace'

function jsonRes(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('B09 V4CaseWorkspaceHost security, stale response, and case switching', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  afterEach(() => {
    cleanup()
  })

  it('never renders hardcoded LS-SIM fixtures or client-side role toggle buttons', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      jsonRes({ detail: 'not registered' }, 503),
    )

    render(
      <V4CaseWorkspaceHost
        caseId="case-real-1"
        accountId="user-1"
        serverRole="officer"
        authToken="jwt-1"
      />,
    )

    await waitFor(() => {
      expect(screen.getByText('v4 workflow endpoint unavailable')).toBeTruthy()
    })
    expect(screen.queryByText(/LS-SIM/i)).toBeNull()
    expect(screen.queryByRole('button', { name: /admin/i })).toBeNull()
    expect(screen.queryByRole('button', { name: /supervisor/i })).toBeNull()
  })

  it('denies cross-role access on 403 and rejects mismatched response scope', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(jsonRes({}, 403))
    const { rerender } = render(
      <V4CaseWorkspaceHost
        caseId="case-a"
        accountId="user-1"
        serverRole="citizen"
        authToken="jwt-1"
      />,
    )
    await waitFor(() => {
      expect(screen.getByText('Access denied')).toBeTruthy()
    })

    // Response claims different role than requested -> client refuses to render it
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      jsonRes({
        caseId: 'case-b',
        trackingRef: 'LS-2026-WRONG',
        epoch: 1,
        revision: 1,
        officialStatus: 'ASSIGNED',
        role: 'admin',
        ownerLabel: 'Admin',
        blockerSummary: null,
        nextPermittedAction: null,
        slaDueIso: null,
      }),
    )
    rerender(
      <V4CaseWorkspaceHost
        caseId="case-b"
        accountId="user-1"
        serverRole="citizen"
        authToken="jwt-1"
      />,
    )
    await waitFor(() => {
      expect(screen.getByText(/Response scope did not match/i)).toBeTruthy()
    })
    expect(screen.queryByText('LS-2026-WRONG')).toBeNull()
  })

  it('clears prior case immediately on switch and ignores late stale responses', async () => {
    let resolveFirst!: (res: Response) => void
    let resolveSecond!: (res: Response) => void

    vi.spyOn(globalThis, 'fetch')
      .mockImplementationOnce(
        () =>
          new Promise<Response>((resolve) => {
            resolveFirst = resolve
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise<Response>((resolve) => {
            resolveSecond = resolve
          }),
      )

    const { rerender } = render(
      <V4CaseWorkspaceHost
        caseId="case-1"
        accountId="user-1"
        serverRole="officer"
        authToken="jwt-1"
      />,
    )
    expect(screen.getByText('Loading case packet…')).toBeTruthy()

    rerender(
      <V4CaseWorkspaceHost
        caseId="case-2"
        accountId="user-1"
        serverRole="officer"
        authToken="jwt-1"
      />,
    )
    expect(screen.getByText('Loading case packet…')).toBeTruthy()

    // Resolve case-2 first, then late case-1 response must be ignored
    resolveSecond(
      jsonRes({
        caseId: 'case-2',
        trackingRef: 'LS-REAL-TWO',
        epoch: 2,
        revision: 3,
        officialStatus: 'IN_PROGRESS',
        role: 'officer',
        ownerLabel: 'Officer Two',
        blockerSummary: null,
        nextPermittedAction: 'Inspect valve',
        slaDueIso: '2026-12-30T12:00:00Z',
      }),
    )
    await waitFor(() => {
      expect(screen.getByText('LS-REAL-TWO')).toBeTruthy()
    })

    resolveFirst(
      jsonRes({
        caseId: 'case-1',
        trackingRef: 'LS-REAL-STALE',
        epoch: 1,
        revision: 1,
        officialStatus: 'ASSIGNED',
        role: 'officer',
        ownerLabel: 'Officer One',
        blockerSummary: null,
        nextPermittedAction: 'Old action',
        slaDueIso: null,
      }),
    )
    await new Promise((r) => setTimeout(r, 30))
    expect(screen.getByText('LS-REAL-TWO')).toBeTruthy()
    expect(screen.queryByText('LS-REAL-STALE')).toBeNull()
  })

  it('renders citizen consultation card in English, Hindi, and Marathi', () => {
    const { rerender } = render(
      <CitizenConsultationCard
        trackingRef="LS-CASE-1"
        cycleId="cyc-1"
        evidenceVersion={1}
        locale="en"
        officialSlaDueIso="2026-12-28T18:00:00+05:30"
        acknowledgementDueIso="2026-12-26T09:00:00+05:30"
        committedCompletionIso="2026-12-27T18:00:00+05:30"
        citizenDueIso="2027-01-01T09:00:00+05:30"
      />,
    )
    expect(screen.getByText('Repair reported • please verify')).toBeTruthy()

    rerender(
      <CitizenConsultationCard
        trackingRef="LS-CASE-1"
        cycleId="cyc-1"
        evidenceVersion={1}
        locale="hi"
        officialSlaDueIso="2026-12-28T18:00:00+05:30"
        acknowledgementDueIso="2026-12-26T09:00:00+05:30"
        committedCompletionIso="2026-12-27T18:00:00+05:30"
        citizenDueIso="2027-01-01T09:00:00+05:30"
      />,
    )
    expect(screen.getByText('मरम्मत की सूचना दी गई • कृपया पुष्टि करें')).toBeTruthy()

    rerender(
      <CitizenConsultationCard
        trackingRef="LS-CASE-1"
        cycleId="cyc-1"
        evidenceVersion={1}
        locale="mr"
        officialSlaDueIso="2026-12-28T18:00:00+05:30"
        acknowledgementDueIso="2026-12-26T09:00:00+05:30"
        committedCompletionIso="2026-12-27T18:00:00+05:30"
        citizenDueIso="2027-01-01T09:00:00+05:30"
      />,
    )
    expect(screen.getByText('दुरुस्ती नोंदवली • कृपया पडताळणी करा')).toBeTruthy()
  })

  it('loads real proof items, submits consultation reply when enabled, and refreshes signed link', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input)
      if (url.includes('/v4/workspace/citizen/cases/case-live-1')) {
        return jsonRes({
          caseId: 'case-live-1',
          trackingRef: 'LS-LIVE-1',
          epoch: 2,
          revision: 3,
          officialStatus: 'RESOLUTION_PENDING_REVIEW',
          role: 'citizen',
          ownerLabel: 'Officer D002',
          blockerSummary: null,
          nextPermittedAction: 'Verify repair outcome',
          slaDueIso: '2026-12-30T12:00:00Z',
          consultation: {
            cycleId: 'cyc-live-1',
            evidenceVersion: 2,
            officialSlaDueIso: '2026-12-30T12:00:00Z',
            acknowledgementDueIso: '2026-12-26T12:00:00Z',
            committedCompletionIso: '2026-12-29T12:00:00Z',
            citizenDueIso: '2027-01-02T12:00:00Z',
          },
          proofPackage: {
            packageId: 'pkg-live-1',
            version: 2,
            attemptNumber: 1,
            cycleId: 'cyc-live-1',
            requiresPhoto: false,
            consultationDueIso: '2027-01-02T12:00:00Z',
          },
          capabilities: {
            canUploadProof: true,
            canSubmitConsultation: true,
            canViewNotices: true,
            canViewCoverage: false,
            canSubmitReview: false,
            canViewRecurrence: false,
          },
        })
      }
      if (url.includes('/v4/proof/packages/pkg-live-1/evidence')) {
        return jsonRes([
          {
            evidence_id: 'ev-real-1',
            package_id: 'pkg-live-1',
            package_version: 2,
            case_id: 'case-live-1',
            source_role: 'officer',
            original_filename: 'valve-check.jpg',
            verified_mime_type: 'image/jpeg',
            upload_state: 'FINALIZED',
            received_at: '2026-12-26T10:00:00Z',
            flagged_reuse: false,
          },
        ])
      }
      if (url.includes('/v4/notices/cases/case-live-1/receipts')) {
        return jsonRes([
          {
            action_id: 'act-1',
            channel: 'in_app',
            receipt_status: 'delivered',
            template_revision: 'v4-notice-tpl-1.0.0',
            recorded_at: '2026-12-26T10:05:00Z',
            delivered_at: '2026-12-26T10:05:00Z',
            redacted_facts: { message: 'Repair reported • please verify for case LS-LIVE-1.' },
          },
        ])
      }
      if (url.includes('/v4/proof/evidence/ev-real-1/signed-link')) {
        return jsonRes({
          evidence_id: 'ev-real-1',
          derivative_id: 'drv-1',
          role_scope: 'citizen_owner',
          signed_url: 'https://private.example.invalid/drv-1',
          expires_at: '2026-12-26T10:20:00Z',
        })
      }
      if (url.includes('/v4/consultation/cycles/cyc-live-1/replies') && init?.method === 'POST') {
        return jsonRes(
          {
            reply: {
              reply_id: 'rep-1',
              cycle_id: 'cyc-live-1',
              case_id: 'case-live-1',
              outcome: 'confirm',
              server_received_at: '2026-12-26T10:10:00Z',
              is_late: false,
              is_effective: true,
            },
            immediate_work_required: false,
            triggers_stale_packet_recheck: false,
          },
          201,
        )
      }
      return jsonRes({}, 404)
    })

    render(
      <V4CaseWorkspaceHost
        caseId="case-live-1"
        accountId="cit-1"
        serverRole="citizen"
        authToken="jwt-cit-1"
        locale="en"
      />,
    )

    await waitFor(() => {
      expect(screen.getByText('valve-check.jpg')).toBeTruthy()
    })
    expect(screen.getByText('Repair reported • please verify for case LS-LIVE-1.')).toBeTruthy()

    const resolvedBtn = screen.getByRole('button', { name: 'Resolved' })
    expect((resolvedBtn as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(resolvedBtn)
    await waitFor(() => {
      expect(screen.getByText('Your verification response was recorded.')).toBeTruthy()
    })

    fireEvent.click(screen.getByRole('button', { name: 'Refresh link' }))
    await waitFor(() => {
      expect(screen.getByText('Open sanitized proof')).toBeTruthy()
    })
    expect(fetchSpy).toHaveBeenCalled()
  })

  it('keeps consultation disabled when server capability denies submission', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input)
      if (url.includes('/v4/workspace/citizen/cases/case-ro-1')) {
        return jsonRes({
          caseId: 'case-ro-1',
          trackingRef: 'LS-RO-1',
          epoch: 1,
          revision: 1,
          officialStatus: 'ASSIGNED',
          role: 'citizen',
          ownerLabel: 'Officer',
          blockerSummary: null,
          nextPermittedAction: null,
          slaDueIso: null,
          consultation: {
            cycleId: 'cyc-ro-1',
            evidenceVersion: 1,
            officialSlaDueIso: '2026-12-30T12:00:00Z',
            acknowledgementDueIso: '2026-12-26T12:00:00Z',
            committedCompletionIso: '2026-12-29T12:00:00Z',
            citizenDueIso: '2027-01-02T12:00:00Z',
          },
          capabilities: {
            canUploadProof: false,
            canSubmitConsultation: false,
            canViewNotices: false,
            canViewCoverage: false,
            canSubmitReview: false,
            canViewRecurrence: false,
            disabledReason: 'Consultation window is read-only.',
          },
        })
      }
      return jsonRes([], 200)
    })

    render(
      <V4CaseWorkspaceHost
        caseId="case-ro-1"
        accountId="cit-1"
        serverRole="citizen"
        authToken="jwt-cit-1"
        locale="hi"
      />,
    )

    await waitFor(() => {
      expect(screen.getByText('Consultation window is read-only.')).toBeTruthy()
    })
    const btn = screen.getByRole('button', { name: 'हल हो गया' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
  })
})
