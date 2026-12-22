import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ResolutionFeedbackDisputePanel } from '../../components/ResolutionFeedbackDisputePanel'
import { LocaleProvider } from '../../i18n/LocaleContext'
import * as loksunoApi from '../../services/loksunoApi'
import type { ResolutionFeedbackOverviewResponse } from '../../types/citizen'
import { EvidenceAnalysisCard } from '../ai-case/EvidenceAnalysisCard'
import { ResolutionVerificationCard } from '../ai-case/ResolutionVerificationCard'
import { validateClientEvidenceFile } from '../evidence/evidence-utils'

describe('D2 Day 3: Evidence quality hints, comparison states, and B5 allowed/denied disputes', () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
  })

  it('flags oversized/wrong evidence files and renders metadata-only quality hints', () => {
    const tooBig = new File([new Uint8Array(1024)], 'huge_photo.jpg', { type: 'image/jpeg' })
    Object.defineProperty(tooBig, 'size', { value: 11 * 1024 * 1024 })
    expect(validateClientEvidenceFile(tooBig)).toBe('too_large')

    const wrongExt = new File(['abc'], 'script.exe', { type: 'application/x-msdownload' })
    expect(validateClientEvidenceFile(wrongExt)).toBe('invalid_type')

    render(
      <LocaleProvider>
        <EvidenceAnalysisCard
          analysis={{
            evidence_id: 'ev-blur-1',
            mime_type: 'image/png',
            visible_observations: [],
            issue_characteristics: ['road_surface_damage'],
            relevance_hint: 'Potentially related to reported pothole, subject to officer check.',
            quality_feedback: 'Photo appears blurry or out of focus; hold camera steady.',
            confidence: 0.48,
            confidence_band: 'low',
            uncertainty_notes: ['Metadata-only check (no raw image pixels were inspected).'],
            is_official_verification: false,
          }}
        />
        <ResolutionVerificationCard
          verification={{
            grievance_id: 'grv-comp-1',
            resolution_summary: 'Marked repaired.',
            addressed_points: [],
            unresolved_points: ['Completion evidence appears irrelevant or mismatched.'],
            citizen_explanation: 'Review recommended; does not change official status directly.',
            recommends_reopen_or_dispute: true,
            confidence: 0.35,
            evidence_comparison_status: 'irrelevant',
            check_mode: 'metadata_and_text_only',
            official_status_changed: false,
          }}
        />
      </LocaleProvider>,
    )

    expect(screen.getByText(/Photo appears blurry or out of focus/)).toBeInTheDocument()
    expect(screen.getByText(/Official verification: No/)).toBeInTheDocument()
    expect(
      screen.getByText(/Metadata-only check \(no raw image pixels were inspected\)\./),
    ).toBeInTheDocument()
    expect(screen.getByText('Evidence: irrelevant')).toBeInTheDocument()
  })

  it('allows citizen dispute review request without mutating status directly and surfaces denied B5 errors', async () => {
    const initialOverview: ResolutionFeedbackOverviewResponse = {
      grievance_id: 'grv-d3-1',
      tracking_ref: 'LS-2026-DAY301',
      canonical_status: 'RESOLVED',
      eligible_for_feedback: true,
      eligible_for_dispute: true,
      has_active_dispute: false,
      o3_integration_status: 'PENDING_O3_ENGINE',
      feedback: null,
      disputes: [],
    }

    vi.spyOn(loksunoApi, 'submitResolutionDispute').mockResolvedValueOnce({
      id: 'disp-001',
      grievance_id: 'grv-d3-1',
      tracking_ref: 'LS-2026-DAY301',
      resolution_attempt_id: null,
      dispute_reason: 'Completion photo shows a different street corner',
      supporting_explanation: 'Our lane pipe is still leaking after the update.',
      grievance_status_at_dispute: 'RESOLVED',
      review_status: 'PENDING',
      related_status_history_id: null,
      review_decision_note: null,
      reviewed_at: null,
      created_at: '2026-12-22T17:00:00Z',
      o3_transition_applied: false,
      evidence_items: [],
    })

    const onOverviewChange = vi.fn()
    render(
      <LocaleProvider>
        <ResolutionFeedbackDisputePanel
          grievanceRefOrId="LS-2026-DAY301"
          initialOverview={initialOverview}
          onOverviewChange={onOverviewChange}
        />
      </LocaleProvider>,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Dispute this resolution' }))
    fireEvent.change(screen.getByLabelText('Dispute reason'), {
      target: { value: 'Completion photo shows a different street corner' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit Dispute Request' }))

    await waitFor(() => {
      expect(onOverviewChange).toHaveBeenCalledTimes(1)
    })
    const updatedOverview = onOverviewChange.mock.calls[0]?.[0]
    expect(updatedOverview.canonical_status).toBe('RESOLVED')
    expect(updatedOverview.has_active_dispute).toBe(true)
    expect(updatedOverview.disputes[0].review_status).toBe('PENDING')

    cleanup()

    // Denied B5 case (e.g. unauthorized viewer / 403) renders explicit alert error
    vi.spyOn(loksunoApi, 'submitResolutionDispute').mockRejectedValueOnce(
      new loksunoApi.LokSunoApiError(403, 'Restricted evidence or unauthorized dispute action.'),
    )
    render(
      <LocaleProvider>
        <ResolutionFeedbackDisputePanel
          grievanceRefOrId="LS-2026-DAY302"
          initialOverview={{
            ...initialOverview,
            grievance_id: 'grv-d3-2',
            tracking_ref: 'LS-2026-DAY302',
          }}
        />
      </LocaleProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Dispute this resolution' }))
    fireEvent.change(screen.getByLabelText('Dispute reason'), {
      target: { value: 'Requesting independent check' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit Dispute Request' }))

    await waitFor(() => {
      expect(
        screen.getByText(/Restricted evidence or unauthorized dispute action\./),
      ).toBeInTheDocument()
    })
  })
})
