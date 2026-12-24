import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { formatLocalizedDate } from '../../i18n/i18n'
import { LocaleProvider } from '../../i18n/LocaleContext'
import * as loksunoApi from '../../services/loksunoApi'
import type { GrievanceDetail } from '../../types/citizen'
import * as aiCase from '../ai-case'
import { GrievanceDetailScreen } from './GrievanceDetailScreen'

function baseDetail(overrides: Partial<GrievanceDetail> = {}): GrievanceDetail {
  return {
    id: 'grv-qa-12',
    tracking_ref: 'LS-2026-QA12',
    title: 'Overflowing drain near bus stand',
    description: 'Drain overflowing continuously for three days.',
    category_id: 'C003',
    category_name: 'Sanitation',
    subcategory: 'Drainage',
    department_name: 'Sanitation Department',
    taluka_name: 'Nanded',
    locality: 'Shivaji Nagar',
    canonical_status: 'SUBMITTED',
    status_label: 'Submitted',
    priority: 'MEDIUM',
    is_sensitive: false,
    identity_hiding: false,
    sla_days: 5,
    sla_due_at: '2026-12-27T19:37:10+00:00',
    attachments: [],
    status_history: [
      {
        id: 'h-1',
        from_status: null,
        to_status: 'SUBMITTED',
        to_status_label: 'Submitted',
        actor_kind: 'citizen',
        reason_code: 'INTAKE',
        safe_note: 'Submitted online',
        created_at: '2026-12-23T08:00:00Z',
      },
    ],
    created_at: '2026-12-23T08:00:00Z',
    updated_at: '2026-12-23T08:00:00Z',
    ...overrides,
  }
}

describe('QA Sprint Batch 1 — QA-05, QA-12, QA-13', () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
  })

  it('QA-05: formats UTC instant near midnight in India time (Asia/Kolkata)', () => {
    const formatted = formatLocalizedDate('2026-12-27T19:37:10+00:00', 'en-IN')
    expect(formatted).toContain('28')
    expect(formatted).toContain('2026')
    const dateOnly = formatLocalizedDate('2026-12-28', 'en-IN')
    expect(dateOnly).toContain('28')
  })

  it('QA-12: hides Resolution Comparison Checklist on SUBMITTED grievance and omits internal (B08) tag', () => {
    render(
      <LocaleProvider>
        <GrievanceDetailScreen
          detail={baseDetail({ canonical_status: 'SUBMITTED' })}
          isLoading={false}
          errorMessage={null}
          justSubmitted={false}
          showResolutionFeedback={true}
          onBack={vi.fn()}
          onRetry={vi.fn()}
        />
      </LocaleProvider>,
    )

    expect(screen.queryByText(/Resolution Comparison Checklist/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/\(B08\)/i)).not.toBeInTheDocument()
  })

  it('QA-13: does NOT treat citizen supplementary post-resolution attachments as officer proof', async () => {
    vi.spyOn(loksunoApi, 'fetchCitizenResolutionEvidence').mockResolvedValue({
      grievance_id: 'grv-qa-13',
      tracking_ref: 'LS-2026-QA13',
      canonical_status: 'RESOLVED',
      capabilities: {
        max_resolution_files_per_attempt: 5,
        max_dispute_files_per_dispute: 5,
        max_image_file_size_mb: 10,
        max_image_dimension_px: 4096,
        allowed_resolution_mime_types: ['image/jpeg', 'image/png'],
        allowed_dispute_mime_types: ['image/jpeg', 'image/png'],
        video: {
          enabled: false,
          max_file_size_mb: 25,
          max_duration_seconds: 60,
          allowed_mime_types: [],
        },
      },
      attempts: [],
      staged_dispute_evidence: [],
      finalized_dispute_evidence: [],
    })
    const verifySpy = vi.spyOn(aiCase, 'verifyResolutionWithAi').mockResolvedValue({
      grievance_id: 'grv-qa-13',
      resolution_summary: 'No official officer resolution notes recorded.',
      addressed_points: [],
      unresolved_points: ['No post-resolution photo or inspection proof attached.'],
      citizen_explanation: 'Metadata check complete.',
      recommends_reopen_or_dispute: true,
      confidence: 0.35,
      evidence_comparison_status: 'missing',
      official_status_changed: false,
    })

    const detail = baseDetail({
      id: 'grv-qa-13',
      tracking_ref: 'LS-2026-QA13',
      canonical_status: 'RESOLVED',
      status_label: 'Resolved',
      attachments: [
        {
          id: 'cit-supp-1',
          grievance_id: 'grv-qa-13',
          original_filename: 'citizen_still_broken.jpg',
          verified_mime_type: 'image/jpeg',
          file_size_bytes: 9500,
          sha256: 'abc',
          scan_status: 'CLEAN',
          visibility: 'CASE_RESTRICTED',
          exif_stripped: true,
          created_at: '2026-12-24T10:00:00Z',
        },
      ],
      status_history: [
        {
          id: 'h-r',
          from_status: 'IN_PROGRESS',
          to_status: 'RESOLVED',
          to_status_label: 'Resolved',
          actor_kind: 'officer',
          reason_code: 'REPAIRED',
          safe_note: 'Cleaned drain.',
          created_at: '2026-12-24T09:00:00Z',
        },
      ],
    })

    render(
      <LocaleProvider>
        <GrievanceDetailScreen
          detail={detail}
          isLoading={false}
          errorMessage={null}
          justSubmitted={false}
          showResolutionFeedback={true}
          onBack={vi.fn()}
          onRetry={vi.fn()}
        />
      </LocaleProvider>,
    )

    expect(screen.getByText('Resolution Comparison Checklist')).toBeInTheDocument()
    expect(screen.queryByText(/\(B08\)/i)).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Compare Resolution Checklist/i }))
    await waitFor(() => {
      expect(verifySpy).toHaveBeenCalledTimes(1)
    })
    expect(verifySpy.mock.calls[0][0].resolution_evidence_attached).toBe(false)
    expect(verifySpy.mock.calls[0][0].completion_evidence_ids).toEqual([])
  })
})
