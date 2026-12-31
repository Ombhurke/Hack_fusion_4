import React from 'react'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { ContractorAutomationPanel } from './ContractorAutomationPanel'
import { ContractorPortalPage } from './ContractorPortalPage'
import { ContractorEvidenceReviewSection } from '../officer-portal/ContractorEvidenceReviewSection'
import * as contractorApi from './contractorApi'
import * as fieldworkApi from '../department-ai/fieldworkApi'

const Wrap: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <AccessibilityProvider>
    <LocaleProvider>{children}</LocaleProvider>
  </AccessibilityProvider>
)

describe('Officer-only photo assessment line', () => {
  const photo = (id: string, evidence_role: 'BEFORE' | 'AFTER', verification_status = 'PENDING_REVIEW') => ({
    id, evidence_role, verification_status, assignment_id: 'a1', grievance_id: 'g1', original_filename: `${id}.jpg`,
    gps_source: 'exif', gps_verification_status: 'WITHIN_RADIUS', completion_notes: '', review_reason: null,
    submitted_at: '2026-12-31T06:00:00Z',
  })
  const workspace = (evidence: ReturnType<typeof photo>[]) =>
    vi.spyOn(contractorApi, 'fetchContractorWorkspace').mockResolvedValue({
      assignments: [{ id: 'a1', grievance_id: 'g1', contractor_name: 'Unit 1', evidence }],
    } as never)
  const answer = (over: Partial<contractorApi.OfficerProofAssessment>) =>
    vi.spyOn(contractorApi, 'fetchOfficerProofAssessment').mockResolvedValue({
      assignment_id: 'a1', verdict: 'SAME_SPOT_WORK_VISIBLE', combined_score: 82,
      one_line_summary: 'Same spot, visible change (GPS 24.5 m · Scene 74% · Change 18%)', ...over,
    } as contractorApi.OfficerProofAssessment)
  const show = (refreshToken = 0) => (
    <Wrap><ContractorEvidenceReviewSection trackingRef="LS-1" grievanceId="g1" refreshToken={refreshToken} /></Wrap>
  )
  const both = [photo('after', 'AFTER'), photo('before', 'BEFORE')]

  it('shows one line with a tone and leaves every review button alone', async () => {
    workspace(both)
    const assess = answer({})
    const { rerender } = render(show())
    const line = await screen.findByText('Verification score: 82/100 · Same spot, visible change (GPS 24.5 m · Scene 74% · Change 18%)')
    expect(line).toHaveAttribute('data-tone', 'success')
    expect(screen.getAllByText(/Verification score/)).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Approve & Resolve' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Reject to Rework' })).toBeEnabled()
    expect(assess).toHaveBeenCalledTimes(1)
    rerender(show(1))
    await waitFor(() => expect(assess).toHaveBeenCalledTimes(2))
  })
  it.each([
    ['LIKELY_DUPLICATE_IMAGE', 'danger'], ['LOCATION_MISMATCH', 'danger'], ['SAME_SPOT_LOW_CHANGE', 'warning'],
    ['SAME_GPS_DIFFERENT_SCENE', 'warning'], ['GPS_MISSING_REVIEW', 'warning'],
  ] as const)('gives %s the %s tone', async (verdict, tone) => {
    workspace(both)
    answer({ verdict, combined_score: 15 })
    const { unmount } = render(show())
    expect(await screen.findByText(/^Verification score: 15\/100/)).toHaveAttribute('data-tone', tone)
    unmount()
  })
  it('stays quiet when the photos cannot be compared', async () => {
    workspace(both)
    answer({ verdict: 'INSUFFICIENT_DATA', combined_score: 0, one_line_summary: 'Photos could not be loaded' })
    const { unmount } = render(show())
    expect(await screen.findByText('Verification score unavailable · Photos could not be loaded')).toHaveAttribute('data-tone', 'neutral')
    unmount()
    vi.spyOn(contractorApi, 'fetchOfficerProofAssessment').mockRejectedValue(new Error('offline'))
    render(show())
    expect(await screen.findByText('Verification score unavailable')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByRole('button', { name: 'Approve & Resolve' })).toBeEnabled()
  })
  it('asks only when a BEFORE and an AFTER photo are both active', async () => {
    workspace([photo('after', 'AFTER'), photo('before', 'BEFORE', 'REJECTED')])
    const assess = answer({})
    assess.mockClear()
    render(show())
    await screen.findByText('after.jpg')
    expect(assess).not.toHaveBeenCalled()
    expect(screen.queryByText(/Verification score/)).toBeNull()
  })
  it('never reaches the contractor page', async () => {
    const assess = answer({})
    assess.mockClear()
    window.history.pushState({}, '', '/contractor/respond?assignment=a1&token=tok123456')
    vi.spyOn(contractorApi, 'fetchContractorPortalAssignment').mockResolvedValue({
      assignment_id: 'a1', tracking_ref: 'LS-1', grievance_title: 'Pothole', grievance_summary: '', location_label: 'Nanded',
      department_name: 'PWD', contractor_name: 'Unit 1', assignment_status: 'IN_PROGRESS', work_instructions: 'Fix it',
      visit_date: '2026-12-31', visit_window_start: '10:00:00', visit_window_end: '12:00:00',
      resolution_deadline: '2026-12-31T12:00:00Z', confirmation_deadline: '2026-12-31T12:00:00Z',
      confirmation_decision_note: null, confirmed_at: null, evidence: both,
    } as never)
    const { container } = render(<Wrap><ContractorPortalPage /></Wrap>)
    await waitFor(() => expect(container.textContent).toContain('LS-1'))
    expect(container.textContent).not.toMatch(/Verification score|duplicate image|visible change/i)
    expect(assess).not.toHaveBeenCalled()
  })
})

describe('Group 3 Contractor Assignment & Multi-Channel UI', () => {
  it('renders honest readiness banners, assignments, evidence verification, and logs', async () => {
    vi.spyOn(fieldworkApi, 'fetchActiveFieldContacts').mockResolvedValue([
      {
        id: 'con-1',
        document_id: 'd1',
        document_version_id: 'v1',
        department_id: 'dept-1',
        sheet_name: 'Sheet1',
        row_number: 1,
        full_name: 'Nanded Sanitation Unit',
        email: 'con@field.in',
        email_valid: true,
        designation: 'Contractor',
        field_team: 'Unit 1',
        responsibilities: null,
        jurisdiction_label: null,
        zone_or_ward: null,
        validation_issues: [],
        is_active: true,
      },
    ])

    vi.spyOn(contractorApi, 'fetchContractorWorkspace').mockResolvedValue({
      readiness: {
        email: {
          channel: 'EMAIL',
          configured: false,
          mode: 'disabled',
          sender_identity: null,
          reason: 'SMTP unconfigured',
        },
        whatsapp: {
          channel: 'WHATSAPP',
          configured: true,
          mode: 'twilio_sandbox',
          sender_identity: 'whatsapp:+14155238886',
          reason: 'Twilio WhatsApp ready',
        },
        voice_call: {
          channel: 'PHONE_CALL',
          configured: false,
          mode: 'unconfigured',
          sender_identity: null,
          reason: 'TWILIO_VOICE_FROM missing',
        },
      },
      summary: {
        total_active: 1,
        pending_confirmation: 0,
        accepted: 0,
        in_progress: 0,
        awaiting_evidence_verification: 1,
        rejected_or_expired: 0,
        overdue_confirmations: 0,
        overdue_resolutions: 0,
        failed_notifications: 1,
      },
      assignments: [
        {
          id: 'a-1',
          grievance_id: 'g-1',
          tracking_ref: 'LS-2026-G3',
          grievance_title: 'Blocked drain',
          grievance_summary: 'Overflowing manhole',
          location_label: 'Nanded',
          department_id: 'dept-1',
          department_name: 'Sanitation Department',
          contractor_contact_id: 'con-1',
          contractor_name: 'Nanded Sanitation Unit',
          contractor_field_team: 'Unit 1',
          contractor_email_masked: 'co***@field.in',
          contractor_phone_masked: '+919****6040',
          field_visit_schedule_id: null,
          assignment_status: 'COMPLETED',
          work_instructions: 'Clear chamber',
          visit_date: '2026-12-29',
          visit_window_start: '10:00:00',
          visit_window_end: '13:00:00',
          resolution_deadline: new Date().toISOString(),
          confirmation_deadline: new Date().toISOString(),
          confirmation_decision_note: 'Accepted',
          confirmed_at: new Date().toISOString(),
          started_at: new Date().toISOString(),
          completed_at: new Date().toISOString(),
          reassigned_from_id: null,
          phone_fallback_attempts: 1,
          phone_fallback_max_attempts: 2,
          phone_fallback_next_at: null,
          phone_fallback_last_status: 'PROVIDER_NOT_CONFIGURED',
          confirmation_link_preview: null,
          communications: [
            {
              id: 'c-1',
              assignment_id: 'a-1',
              grievance_id: 'g-1',
              audience: 'CONTRACTOR',
              channel: 'WHATSAPP',
              event_stage: 'ASSIGNMENT_DISPATCH',
              recipient_masked: '+919****6040',
              subject: null,
              body_preview: 'Assigned drain',
              delivery_status: 'SENT',
              provider_name: 'twilio_whatsapp',
              provider_message_sid: 'SM1',
              error_code: null,
              error_detail: null,
              retry_count: 0,
              attempted_at: new Date().toISOString(),
            },
          ],
          evidence: [
            {
              id: 'ev-1',
              assignment_id: 'a-1',
              grievance_id: 'g-1',
              original_filename: 'drain-fixed.jpg',
              verified_mime_type: 'image/jpeg',
              file_size_bytes: 12000,
              sha256: 'abc',
              gps_latitude: 19.1663,
              gps_longitude: 77.3104,
              gps_source: 'exif',
              completion_notes: 'Cleared',
              verification_status: 'PENDING_REVIEW',
              review_reason: null,
              reviewed_at: null,
              submitted_at: new Date().toISOString(),
            },
          ],
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        },
      ],
      recent_communications: [],
    })

    const verifySpy = vi.spyOn(contractorApi, 'verifyCompletionEvidence').mockResolvedValue({
      id: 'ev-1',
      assignment_id: 'a-1',
      grievance_id: 'g-1',
      original_filename: 'drain-fixed.jpg',
      verified_mime_type: 'image/jpeg',
      file_size_bytes: 12000,
      sha256: 'abc',
      gps_latitude: 19.1663,
      gps_longitude: 77.3104,
      gps_source: 'exif',
      completion_notes: 'Cleared',
      verification_status: 'APPROVED',
      review_reason: 'Approved',
      reviewed_at: new Date().toISOString(),
      submitted_at: new Date().toISOString(),
    })

    render(
      <Wrap>
        <ContractorAutomationPanel
          departmentId="dept-1"
          grievanceRefOrId="LS-2026-G3"
          allowCreate={true}
        />
      </Wrap>,
    )

    await waitFor(() => {
      expect(screen.getByText('EMAIL')).toBeInTheDocument()
      expect(screen.getByText('WHATSAPP')).toBeInTheDocument()
      expect(screen.getByText('PHONE_CALL')).toBeInTheDocument()
      expect(screen.getByText('Configured')).toBeInTheDocument()
      expect(screen.getAllByText('Unconfigured')).toHaveLength(2)
      expect(screen.getByText('drain-fixed.jpg')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: /Approve & Resolve/i }))
    await waitFor(() => {
      expect(verifySpy).toHaveBeenCalledWith('ev-1', {
        decision: 'APPROVE',
        reason: 'Approved after reviewing proof.',
        target_terminal_status: 'RESOLVED',
      })
    })
  })

  it('renders contractor token portal and supports assignment confirmation', async () => {
    window.history.pushState({}, '', '/contractor/respond?assignment=a-1&token=tok123456')

    vi.spyOn(contractorApi, 'fetchContractorPortalAssignment').mockResolvedValue({
      assignment_id: 'a-1',
      tracking_ref: 'LS-2026-P9',
      grievance_title: 'Pipe burst',
      grievance_summary: 'Main line leaking',
      location_label: 'Nanded',
      department_name: 'Water Supply',
      contractor_name: 'Nanded Unit',
      assignment_status: 'PENDING_CONFIRMATION',
      work_instructions: 'Seal valve',
      visit_date: '2026-12-29',
      visit_window_start: '10:00:00',
      visit_window_end: '12:00:00',
      resolution_deadline: new Date().toISOString(),
      confirmation_deadline: new Date().toISOString(),
      confirmation_decision_note: null,
      confirmed_at: null,
      evidence: [],
    })
    const respSpy = vi.spyOn(contractorApi, 'respondViaContractorPortal').mockResolvedValue({
      id: 'a-1',
    } as never)

    render(<ContractorPortalPage />)

    await waitFor(() => {
      expect(screen.getByText('LS-2026-P9')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: /Accept assignment/i }))
    await waitFor(() => {
      expect(respSpy).toHaveBeenCalledWith(
        'a-1',
        {
          decision: 'ACCEPT',
          note: '',
          token: 'tok123456',
        },
        { sandbox: false },
      )
    })
  })

  it('locks upload form on rejected/expired assignment and on already-approved AFTER proof', async () => {
    window.history.pushState({}, '', '/contractor/respond?assignment=a-exp&token=tok123456')
    vi.spyOn(contractorApi, 'fetchContractorPortalAssignment').mockResolvedValueOnce({
      assignment_id: 'a-exp',
      tracking_ref: 'LS-2026-EXP',
      grievance_title: 'Pothole repair',
      grievance_summary: 'Main road',
      location_label: 'Nanded',
      department_name: 'PWD',
      contractor_name: 'Worker A',
      assignment_status: 'EXPIRED',
      work_instructions: 'Patch pothole',
      visit_date: '2026-12-29',
      visit_window_start: '10:00:00',
      visit_window_end: '12:00:00',
      resolution_deadline: new Date().toISOString(),
      confirmation_deadline: new Date().toISOString(),
      confirmation_decision_note: null,
      confirmed_at: null,
      evidence: [],
    })
    const { unmount } = render(<ContractorPortalPage />)
    await waitFor(() => {
      expect(screen.getByText(/can no longer accept status changes or photo uploads/i)).toBeInTheDocument()
    })
    expect(screen.queryByRole('button', { name: /Submit .* photo/i })).not.toBeInTheDocument()
    unmount()

    window.history.pushState({}, '', '/contractor/respond?assignment=a-done&token=tok123456')
    vi.spyOn(contractorApi, 'fetchContractorPortalAssignment').mockResolvedValueOnce({
      assignment_id: 'a-done',
      tracking_ref: 'LS-2026-DONE',
      grievance_title: 'Streetlight fixed',
      grievance_summary: 'Pole 4',
      location_label: 'Nanded',
      department_name: 'Electricity',
      contractor_name: 'Om Bhurke',
      assignment_status: 'COMPLETED',
      work_instructions: 'Replace LED bulb',
      visit_date: '2026-12-29',
      visit_window_start: '10:00:00',
      visit_window_end: '12:00:00',
      resolution_deadline: new Date().toISOString(),
      confirmation_deadline: new Date().toISOString(),
      confirmation_decision_note: null,
      confirmed_at: null,
      evidence: [
        {
          id: 'ev-ok',
          assignment_id: 'a-done',
          grievance_id: 'g-done',
          original_filename: 'after.jpg',
          verified_mime_type: 'image/jpeg',
          file_size_bytes: 5000,
          sha256: 'sha1',
          gps_latitude: 19.1,
          gps_longitude: 77.3,
          gps_source: 'exif',
          gps_distance_meters: 42,
          gps_verification_status: 'WITHIN_RADIUS',
          evidence_role: 'AFTER',
          completion_notes: 'Replaced',
          verification_status: 'APPROVED',
          review_reason: 'Verified',
          reviewed_at: new Date().toISOString(),
          submitted_at: new Date().toISOString(),
        },
      ],
    })
    render(<ContractorPortalPage />)
    await waitFor(() => {
      expect(screen.getByText(/Work verified and approved by officer/i)).toBeInTheDocument()
    })
    expect(screen.queryByRole('button', { name: /Submit .* photo/i })).not.toBeInTheDocument()
  })

  it('rejects non-image file selection and warns when uploading AFTER before BEFORE', async () => {
    window.history.pushState({}, '', '/contractor/respond?assignment=a-ip&token=tok123456')
    vi.spyOn(contractorApi, 'fetchContractorPortalAssignment').mockResolvedValue({
      assignment_id: 'a-ip',
      tracking_ref: 'LS-2026-IP',
      grievance_title: 'Cable fault',
      grievance_summary: 'No street lighting',
      location_label: 'Waghala',
      department_name: 'Electricity',
      contractor_name: 'Om Bhurke',
      assignment_status: 'IN_PROGRESS',
      work_instructions: 'Inspect and fix cable',
      visit_date: '2026-12-31',
      visit_window_start: '10:00:00',
      visit_window_end: '12:00:00',
      resolution_deadline: new Date().toISOString(),
      confirmation_deadline: new Date().toISOString(),
      confirmation_decision_note: null,
      confirmed_at: null,
      evidence: [],
    })
    render(<ContractorPortalPage />)
    await waitFor(() => {
      expect(screen.getByText('LS-2026-IP')).toBeInTheDocument()
    })

    // Invalid PDF file blocked client-side.
    const inputs = document.querySelectorAll('input[type="file"]')
    const pdfFile = new File(['%PDF-1.4'], 'doc.pdf', { type: 'application/pdf' })
    fireEvent.change(inputs[1], { target: { files: [pdfFile] } })
    await waitFor(() => {
      expect(screen.getByText(/Only JPEG, PNG, or WebP photograph files are accepted/i)).toBeInTheDocument()
    })

    // Switching to AFTER with no BEFORE photo shows clear recommendation banner.
    fireEvent.click(screen.getByRole('button', { name: /4\. AFTER work photo/i }))
    expect(screen.getByText(/Recommended: upload a/i)).toBeInTheDocument()
  })

  it('shows BEFORE and AFTER review buttons, GPS warning flags, and mandatory reject reason inside Officer Evidence tab', async () => {
    vi.spyOn(contractorApi, 'fetchContractorWorkspace').mockResolvedValue({
      readiness: {
        email: { channel: 'EMAIL', configured: true, mode: 'live', sender_identity: null, reason: '' },
        whatsapp: { channel: 'WHATSAPP', configured: true, mode: 'meta', sender_identity: null, reason: '' },
        voice_call: { channel: 'PHONE_CALL', configured: false, mode: 'disabled', sender_identity: null, reason: '' },
      },
      summary: {
        total_active: 1,
        pending_confirmation: 0,
        accepted: 0,
        in_progress: 0,
        awaiting_evidence_verification: 2,
        rejected_or_expired: 0,
        overdue_confirmations: 0,
        overdue_resolutions: 0,
        failed_notifications: 0,
      },
      assignments: [
        {
          id: 'a-rev',
          grievance_id: 'g-rev',
          tracking_ref: 'LS-2026-REV',
          grievance_title: 'Lamp repair',
          grievance_summary: 'Pole 12',
          location_label: 'Waghala',
          department_id: 'dept-1',
          department_name: 'Electricity',
          contractor_contact_id: 'con-1',
          contractor_name: 'Om Bhurke',
          contractor_field_team: 'Field',
          contractor_email_masked: 'om***@stvincentngp.edu.in',
          contractor_phone_masked: '+919*****4807',
          field_visit_schedule_id: null,
          assignment_status: 'COMPLETED',
          work_instructions: 'Repair lamp',
          visit_date: '2026-12-31',
          visit_window_start: '10:00:00',
          visit_window_end: '12:00:00',
          resolution_deadline: new Date().toISOString(),
          confirmation_deadline: new Date().toISOString(),
          confirmation_decision_note: null,
          confirmed_at: null,
          started_at: null,
          completed_at: null,
          reassigned_from_id: null,
          phone_fallback_attempts: 0,
          phone_fallback_max_attempts: 2,
          phone_fallback_next_at: null,
          phone_fallback_last_status: null,
          confirmation_link_preview: null,
          communications: [],
          evidence: [
            {
              id: 'ev-before',
              assignment_id: 'a-rev',
              grievance_id: 'g-rev',
              original_filename: 'before-site.jpg',
              verified_mime_type: 'image/jpeg',
              file_size_bytes: 9000,
              sha256: 'b1',
              gps_latitude: 19.1,
              gps_longitude: 77.3,
              gps_source: 'exif',
              gps_distance_meters: 45,
              gps_verification_status: 'WITHIN_RADIUS',
              evidence_role: 'BEFORE',
              completion_notes: 'Damaged pole',
              verification_status: 'PENDING_REVIEW',
              review_reason: null,
              reviewed_at: null,
              submitted_at: new Date().toISOString(),
            },
            {
              id: 'ev-after',
              assignment_id: 'a-rev',
              grievance_id: 'g-rev',
              original_filename: 'after-site.jpg',
              verified_mime_type: 'image/jpeg',
              file_size_bytes: 9500,
              sha256: 'a1',
              gps_latitude: 19.2,
              gps_longitude: 77.4,
              gps_source: 'exif',
              gps_distance_meters: 410,
              gps_verification_status: 'OUTSIDE_RADIUS',
              evidence_role: 'AFTER',
              completion_notes: 'Replaced fixture',
              verification_status: 'PENDING_REVIEW',
              review_reason: null,
              reviewed_at: null,
              submitted_at: new Date().toISOString(),
            },
          ],
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        },
      ],
      recent_communications: [],
    })
    const verifySpy = vi.spyOn(contractorApi, 'verifyCompletionEvidence').mockResolvedValue({
      id: 'ev-before',
    } as never)

    render(
      <Wrap>
        <ContractorEvidenceReviewSection trackingRef="LS-2026-REV" grievanceId="g-rev" />
      </Wrap>,
    )

    await waitFor(() => {
      expect(screen.getByText('before-site.jpg')).toBeInTheDocument()
      expect(screen.getByText('after-site.jpg')).toBeInTheDocument()
    })
    expect(screen.getByText(/Within site range \(45\.0 m \/ 150 m\)/i)).toBeInTheDocument()
    expect(screen.getByText(/Outside 150 m \(410\.0 m \/ 150 m\)/i)).toBeInTheDocument()
    expect(screen.getByText(/Location check flagged/i)).toBeInTheDocument()
    expect(screen.getByText(/19\.100000, 77\.300000/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve BEFORE' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve & Resolve' })).toBeInTheDocument()

    // Reject BEFORE enforces min 5 char reason.
    fireEvent.click(screen.getByRole('button', { name: 'Reject BEFORE' }))
    fireEvent.click(screen.getByRole('button', { name: 'Confirm reject' }))
    expect(screen.getByText(/at least 5 characters/i)).toBeInTheDocument()
    expect(verifySpy).not.toHaveBeenCalled()

    // Approve BEFORE succeeds and clearly notes grievance stays open.
    fireEvent.click(screen.getByRole('button', { name: 'Approve BEFORE' }))
    await waitFor(() => {
      expect(screen.getByText(/Grievance stays open until the AFTER photo is approved/i)).toBeInTheDocument()
    })
  })

  it('displays exact coordinates and before-after distance on contractor portal and sanitizes mobile tokens', async () => {
    window.history.pushState({}, '', '/contractor/respond?assignment=a-ba&token=tok123456.,)')
    const fetchSpy = vi.spyOn(contractorApi, 'fetchContractorPortalAssignment').mockResolvedValue({
      assignment_id: 'a-ba',
      tracking_ref: 'LS-TEST-OFFLINE',
      grievance_title: 'Test road repair',
      grievance_summary: 'Checking coordinates',
      location_label: 'Nanded Test Site',
      case_latitude: 19.166321,
      case_longitude: 77.310412,
      max_gps_distance_meters: 150,
      department_name: 'Works',
      contractor_name: 'Tester',
      assignment_status: 'COMPLETED',
      work_instructions: 'Compare photos',
      visit_date: '2026-12-31',
      visit_window_start: '09:00:00',
      visit_window_end: '18:00:00',
      resolution_deadline: new Date().toISOString(),
      confirmation_deadline: new Date().toISOString(),
      confirmation_decision_note: null,
      confirmed_at: null,
      evidence: [],
      before_after_comparison: {
        status: 'MATCHED',
        distance_meters: 28.4,
        max_radius_meters: 150,
        flag_for_review: false,
        before_evidence_id: 'b-1',
        before_filename: 'before.jpg',
        before_latitude: 19.166321,
        before_longitude: 77.310412,
        before_source: 'exif',
        after_evidence_id: 'a-1',
        after_filename: 'after.jpg',
        after_latitude: 19.16655,
        after_longitude: 77.31052,
        after_source: 'exif',
        summary: 'BEFORE and AFTER photos were taken 28.4 m apart (within 150 m range).',
      },
    })

    render(<ContractorPortalPage />)
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith('a-ba', 'tok123456', { sandbox: false })
      expect(screen.getByText(/28\.4 m \/ 150 m limit/i)).toBeInTheDocument()
      expect(screen.getAllByText(/19\.166321, 77\.310412/i).length).toBeGreaterThanOrEqual(1)
      expect(screen.getByText(/19\.166550, 77\.310520/i)).toBeInTheDocument()
      expect(screen.getByText(/Same location range/i)).toBeInTheDocument()
    })
  })
})
