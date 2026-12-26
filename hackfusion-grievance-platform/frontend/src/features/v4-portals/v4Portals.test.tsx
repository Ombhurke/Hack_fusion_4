import { cleanup, render, screen, waitFor } from '@testing-library/react'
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
})
