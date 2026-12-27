import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { V4CoordinationPanel } from './V4CoordinationPanel'

const BASE_SNAPSHOT = {
  caseId: 'case-1',
  trackingRef: 'LS-2026-TEST0001',
  officialStatus: 'ASSIGNED',
  departmentCode: 'D002',
  departmentId: 'dept-d002',
  workOrderTaskId: 'wo-internal-LS-2026-TEST0001-e1',
  workOrderStatus: 'APPROVED_FOR_DISPATCH',
  workOrderRevision: 2,
  epoch: 1,
  threadStatus: 'WAITING',
  checkpointCursor: 'a07:AWAITING_DISPATCH_OR_FIELD_PROOF',
  selectedContactId: 'WS-002',
  contactMatchStatus: 'matched',
  contactMatchNote: 'Best role/responsibility match: Aditya Pawar.',
  contractStatusLabel: 'Coordination contact only (no active contractor contract)',
  contacts: [
    {
      dbId: 'db-ws-002',
      contactId: 'WS-002',
      fullName: 'Aditya Pawar',
      designation: 'Supply Pressure Investigation Engineer',
      fieldTeam: 'Distribution & Pressure Cell',
      email: 'coord@example.org',
      jurisdictionLabel: 'Nagpur Urban',
      responsibilities: 'Low water pressure',
      documentVersionId: 'ver-2',
      rowNumber: 3,
      score: 12,
      matchReasons: ['Category match: low pressure'],
      isSelected: true,
    },
    {
      dbId: 'db-ws-001',
      contactId: 'WS-001',
      fullName: 'Priya Nair',
      designation: 'Pipeline Leakage Maintenance Coordinator',
      fieldTeam: 'Pipeline Repair Unit',
      email: 'coord@example.org',
      jurisdictionLabel: 'Nagpur Urban',
      responsibilities: 'Burst pipes',
      documentVersionId: 'ver-2',
      rowNumber: 2,
      score: 2,
      matchReasons: ['Active department directory entry'],
      isSelected: false,
    },
  ],
  mailbox: {
    connected: true,
    mailboxId: 'mb-1',
    emailAddress: 'desk@example.org',
    status: 'connected',
    deliveryMode: 'live',
    deliveryNotice: 'EMAIL_DELIVERY_MODE=live',
    canSendLive: true,
  },
  citizenAttachments: [],
  drafts: [
    {
      outboundEmailId: 'out-1',
      commId: 'comm-1',
      sendStatus: 'DRAFT',
      recipientEmail: 'coord@example.org',
      recipientName: 'Aditya Pawar',
      recipientDesignation: 'Supply Pressure Investigation Engineer',
      contactId: 'WS-002',
      subject: '[LS-2026-TEST0001] Water Supply Action Request',
      bodyText: 'Dear Aditya Pawar,\nPlease inspect low water pressure.',
      rfc822MessageId: '<msg-1@loksuno>',
      draftSource: 'structured_case_template',
      createdAtIso: '2026-12-26T20:00:00Z',
      updatedAtIso: '2026-12-26T20:00:00Z',
    },
  ],
  dispatches: [],
  communications: [],
  timers: {
    officialSlaDueIso: '2026-12-31T18:30:00Z',
    acknowledgementDueIso: null,
    committedCompletionIso: null,
    citizenVerificationDueIso: null,
    reminderCount: 0,
    maxReminders: 2,
    ackOverdue: false,
    commitmentOverdue: false,
  },
  proofSummary: null,
  consultationSummary: null,
  nextRequiredAction: 'Review the formal email draft and click Approve & Send to dispatch via Gmail.',
}

describe('V4CoordinationPanel', () => {
  it('displays shared-email contacts distinctly and requires explicit approve & send', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => BASE_SNAPSHOT,
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <V4CoordinationPanel
        caseId="case-1"
        role="officer"
        authToken="tok-1"
        apiBaseUrl="http://127.0.0.1:8000/api/v1"
        refreshToken={0}
        onMutated={vi.fn()}
      />,
    )

    await waitFor(() => {
      expect(screen.getByText(/Aditya Pawar — Supply Pressure Investigation Engineer/)).toBeTruthy()
    })
    expect(screen.getByText(/Priya Nair — Pipeline Leakage Maintenance Coordinator/)).toBeTruthy()
    expect(screen.getByText(/Coordination contact only/)).toBeTruthy()
    expect(screen.getByDisplayValue(/\[LS-2026-TEST0001\]/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Approve & send via Gmail' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Sync replies' })).toBeTruthy()

    // Editing draft never triggers send automatically
    const subjectInput = screen.getByDisplayValue(/\[LS-2026-TEST0001\]/)
    fireEvent.change(subjectInput, { target: { value: '[LS-2026-TEST0001] Urgent Valve Check' } })
    expect(fetchMock).toHaveBeenCalledTimes(1)

    vi.unstubAllGlobals()
  })

  it('disables Approve & send cleanly when mailbox is disconnected', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        ...BASE_SNAPSHOT,
        mailbox: {
          ...BASE_SNAPSHOT.mailbox,
          connected: false,
          canSendLive: false,
          status: 'not_configured',
          disabledReason: 'No Gmail mailbox is connected for this department.',
        },
      }),
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <V4CoordinationPanel
        caseId="case-1"
        role="officer"
        authToken="tok-1"
        apiBaseUrl="http://127.0.0.1:8000/api/v1"
        refreshToken={0}
        onMutated={vi.fn()}
      />,
    )

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Approve & send via Gmail' })).toBeTruthy()
    })
    expect(
      (screen.getByRole('button', { name: 'Approve & send via Gmail' }) as HTMLButtonElement).disabled,
    ).toBe(true)
    expect(screen.getAllByText(/No Gmail mailbox is connected/).length).toBeGreaterThanOrEqual(1)

    vi.unstubAllGlobals()
  })

  it('aligns photo checkbox and verification button with rubric & active durable wait', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        ...BASE_SNAPSHOT,
        officialStatus: 'RESOLUTION_PENDING_REVIEW',
        evidencePolicy: {
          rubricVersion: 'water-rubric-v1.0.0',
          evidenceProfile: 'water_pressure_or_supply',
          photoRequired: false,
          isSensitive: false,
          acceptableProofTypes: ['inspection_note_or_document', 'citizen_confirmation'],
          missingProofGuidance: 'Photo optional for low water pressure.',
        },
        consultationSummary: {
          cycleId: 'cyc-LS-2026-TEST0001-e1-v1-abc123',
          status: 'ACTIVE',
          evidenceVersion: 1,
          citizenDueIso: '2026-12-29T21:11:33Z',
          officialSlaDueIso: '2026-12-31T18:30:00Z',
          replyCount: 0,
          waitActive: true,
          waitWakeAtIso: '2026-12-29T21:11:33Z',
        },
      }),
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <V4CoordinationPanel
        caseId="case-1"
        role="officer"
        authToken="tok-1"
        apiBaseUrl="http://127.0.0.1:8000/api/v1"
        refreshToken={0}
        onMutated={vi.fn()}
      />,
    )

    await waitFor(() => {
      expect(screen.getByText(/Non-photo verification allowed/)).toBeTruthy()
    })
    expect(screen.getByText(/water-rubric-v1.0.0/)).toBeTruthy()
    expect(screen.getByText(/durable wait active/)).toBeTruthy()
    const checkbox = screen.getByRole('checkbox', {
      name: /Require photo evidence before closure/,
    }) as HTMLInputElement
    expect(checkbox.checked).toBe(false)
    expect(checkbox.disabled).toBe(false)
    const verifyBtn = screen.getByRole('button', {
      name: 'Verification active',
    }) as HTMLButtonElement
    expect(verifyBtn.disabled).toBe(true)

    vi.unstubAllGlobals()
  })

  it('shows Response received instead of Attach durable wait when citizen already replied', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        ...BASE_SNAPSHOT,
        officialStatus: 'RESOLUTION_PENDING_REVIEW',
        consultationSummary: {
          cycleId: 'cyc-LS-2026-34B4FD2D-e1-v1-d67a87',
          status: 'ACTIVE',
          evidenceVersion: 1,
          citizenDueIso: '2026-12-29T21:11:33Z',
          officialSlaDueIso: '2026-12-31T18:30:00Z',
          replyCount: 1,
          latestOutcome: 'unsure',
          waitActive: false,
          waitState: 'response_received',
        },
      }),
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <V4CoordinationPanel
        caseId="case-1"
        role="officer"
        authToken="tok-1"
        apiBaseUrl="http://127.0.0.1:8000/api/v1"
        refreshToken={0}
        onMutated={vi.fn()}
        section="evidence"
      />,
    )

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Response received' })).toBeTruthy()
    })
    expect((screen.getByRole('button', { name: 'Response received' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.queryByRole('button', { name: 'Attach durable wait' })).toBeNull()
    expect(screen.queryByText(/wait pending recovery/)).toBeNull()
    expect(screen.getByText(/response received \(wait completed\)/)).toBeTruthy()

    vi.unstubAllGlobals()
  })

  it('renders upload proof control and independent 5-axis per-file review controls', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        ...BASE_SNAPSHOT,
        officialStatus: 'RESOLUTION_PENDING_REVIEW',
        proofSummary: {
          packageId: 'pkg-1',
          version: 1,
          requiresPhoto: true,
          evidenceCount: 1,
          finalizedEvidenceCount: 1,
        },
        evidenceItems: [
          {
            sourceKind: 'v4_proof_evidence',
            sourceRefId: 'ev-1',
            packageId: 'pkg-1',
            packageVersion: 1,
            attemptNumber: 1,
            filename: 'repaired_pipe.jpg',
            mimeType: 'image/jpeg',
            sizeBytes: 98000,
            contentSha256: 'abc123def456',
            contentSha256Prefix: 'abc123def456',
            sourceRole: 'officer',
            sourceReceiptLabel: 'pkg-1 v1',
            receivedAtIso: '2026-12-27T04:00:00Z',
            uploadState: 'FINALIZED',
            flaggedReuse: false,
            formatStatus: 'validated_photo',
            relevanceStatus: 'unverified',
            adequacyStatus: 'insufficient',
            verificationStatus: 'pending_officer_verification',
            reviewRevision: 0,
            countsTowardClosure: false,
            canSignLink: true,
            canReview: true,
          },
        ],
      }),
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <V4CoordinationPanel
        caseId="case-1"
        role="officer"
        authToken="tok-1"
        apiBaseUrl="http://127.0.0.1:8000/api/v1"
        refreshToken={0}
        onMutated={vi.fn()}
        section="evidence"
      />,
    )

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Upload proof file' })).toBeTruthy()
    })
    expect(screen.getByText('repaired_pipe.jpg')).toBeTruthy()
    expect(screen.getByText('uploaded: FINALIZED')).toBeTruthy()
    expect(screen.getByText('format: validated_photo')).toBeTruthy()
    expect(screen.getByText('review: pending_officer_verification')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Preview link' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Confirm verified' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Reject' })).toBeTruthy()

    // Selecting Irrelevant disables Confirm verified so irrelevant files cannot be approved
    fireEvent.change(screen.getByLabelText('Relevance for repaired_pipe.jpg'), {
      target: { value: 'irrelevant' },
    })
    expect((screen.getByRole('button', { name: 'Confirm verified' }) as HTMLButtonElement).disabled).toBe(true)

    vi.unstubAllGlobals()
  })

  it('calls the scoped Gmail attachment signed-link endpoint when previewing an inbound email attachment', async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.includes('/attachments/att-gmail-1/signed-link')) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            signed_url: 'https://example.supabase.co/storage/v1/object/sign/Greviance_uploads/pressure.pdf?token=ok',
            expires_at: '2026-12-27T09:00:00Z',
            filename: 'pressure_log.pdf',
            mime_type: 'application/pdf',
          }),
        }
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ...BASE_SNAPSHOT,
          officialStatus: 'RESOLUTION_PENDING_REVIEW',
          evidenceItems: [
            {
              sourceKind: 'inbound_email_attachment',
              sourceRefId: 'att-gmail-1',
              attemptNumber: 1,
              filename: 'pressure_log.pdf',
              mimeType: 'application/pdf',
              sizeBytes: 12000,
              contentSha256: 'deadbeef0123',
              contentSha256Prefix: 'deadbeef0123',
              sourceRole: 'contractor_email',
              sourceReceiptLabel: 'Gmail reply msg-1',
              receivedAtIso: '2026-12-27T04:00:00Z',
              uploadState: 'VALIDATED',
              flaggedReuse: false,
              formatStatus: 'validated_document',
              relevanceStatus: 'unverified',
              adequacyStatus: 'insufficient',
              verificationStatus: 'pending_officer_verification',
              reviewRevision: 0,
              countsTowardClosure: false,
              canSignLink: true,
              canReview: true,
            },
          ],
        }),
      }
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <V4CoordinationPanel
        caseId="case-1"
        role="officer"
        authToken="tok-1"
        apiBaseUrl="http://127.0.0.1:8000/api/v1"
        refreshToken={0}
        onMutated={vi.fn()}
        section="evidence"
      />,
    )

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Preview link' })).toBeTruthy()
    })
    fireEvent.click(screen.getByRole('button', { name: 'Preview link' }))

    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([u]) =>
          String(u).endsWith('/v4/workspace/officer/cases/case-1/attachments/att-gmail-1/signed-link'),
        ),
      ).toBe(true)
    })
    expect(await screen.findByText(/Preview link ready/i)).toBeTruthy()
    const link = screen.getByRole('link', { name: /Open sanitized derivative/i }) as HTMLAnchorElement
    expect(link.href).toContain('pressure.pdf?token=ok')

    vi.unstubAllGlobals()
  })

  it('renders typed semantic badge and omits spoof/ETA labels for authenticated off-topic hold reply', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        ...BASE_SNAPSHOT,
        communications: [
          {
            commId: 'comm-offtopic',
            direction: 'inbound',
            deliveryStatus: 'RECEIVED',
            senderEmail: 'coord@example.org',
            subject: 'Re: [LS-2026-TEST0001]',
            bodyText:
              'Forget the water problem. Please order two headphones.\n\nOn Sun, 27 Dec 2026 at 02:22, coord wrote:\n> old',
            interpretation: 'spoofed_or_ambiguous',
            interpretationSummary: 'Off-topic request demanding headphones.',
            semanticIntent: 'wrong_case_or_unrelated',
            effectMode: 'hold_no_advance',
            dispositionReason: 'hold_no_advance',
            senderAuthFailed: false,
            displayBadge: 'Off-topic / unrelated',
            displayTone: 'slate',
            etaHint: null,
            assessmentSource: 'department_ai_model',
            assessmentModel: 'gemini-3.5-flash-lite',
            claimsCompletion: false,
            hasCompletionProof: false,
            attachments: [],
            createdAtIso: '2026-12-27T09:53:00Z',
          },
        ],
      }),
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <V4CoordinationPanel
        caseId="case-1"
        role="officer"
        authToken="tok-1"
        apiBaseUrl="http://127.0.0.1:8000/api/v1"
        refreshToken={0}
        onMutated={vi.fn()}
        section="conversation"
      />,
    )

    await waitFor(() => {
      expect(screen.getByText('Off-topic / unrelated')).toBeTruthy()
    })
    expect(screen.getByText('no state change')).toBeTruthy()
    expect(screen.getByText(/sender authenticated/i)).toBeTruthy()
    expect(screen.queryByText('spoofed_or_ambiguous')).toBeNull()
    expect(screen.queryByText(/ETA hint:/i)).toBeNull()

    vi.unstubAllGlobals()
  })
})
