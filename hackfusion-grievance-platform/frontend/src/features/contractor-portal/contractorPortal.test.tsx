import React from 'react'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { ContractorAutomationPanel } from './ContractorAutomationPanel'
import { ContractorPortalPage } from './ContractorPortalPage'
import * as contractorApi from './contractorApi'
import * as fieldworkApi from '../department-ai/fieldworkApi'

const Wrap: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <AccessibilityProvider>
    <LocaleProvider>{children}</LocaleProvider>
  </AccessibilityProvider>
)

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

    fireEvent.click(screen.getByRole('button', { name: 'Accept Assignment' }))
    await waitFor(() => {
      expect(respSpy).toHaveBeenCalledWith('a-1', {
        decision: 'ACCEPT',
        note: '',
        token: 'tok123456',
      })
    })
  })
})
