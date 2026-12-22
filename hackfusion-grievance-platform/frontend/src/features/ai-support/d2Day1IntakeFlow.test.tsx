import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { LocaleProvider } from '../../i18n/LocaleContext'
import * as loksunoApi from '../../services/loksunoApi'
import { ConversationalDraftStudio } from '../ai-case/ConversationalDraftStudio'
import * as aiCaseApi from '../ai-case/api'
import {
  cleanCitizenIssueStatement,
  sanitizeLocalityText,
} from './agentDraftEngine'

describe('D2 Day 1: Multilingual intake, extraction, confirmation & no-ticket draft guard', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(loksunoApi, 'fetchCategoryCatalog').mockResolvedValue([
      {
        category_id: 'C010',
        category_name: 'Street Lighting and Electricity',
        subcategory: 'Exposed wire / electrical hazard',
        responsible_department_id: 'dept-elec',
        responsible_department_code: 'D005',
        responsible_department_name: 'Electricity Distribution Department',
        sla_days: 1,
        default_priority: 'CRITICAL',
        sensitive: true,
        identity_hiding: true,
      },
    ])
    vi.spyOn(loksunoApi, 'fetchJurisdictionCatalog').mockResolvedValue([
      {
        id: '00000000-0000-4000-8000-000000000101',
        jurisdiction_code: 'TALUKA-NANDED',
        name: 'Nanded',
        jurisdiction_level: 'TALUKA',
      },
    ])
  })

  it('sanitizes placeholders and conversational filler in multilingual intake helpers', () => {
    expect(sanitizeLocalityText('Current GPS Location')).toBe('')
    expect(sanitizeLocalityText('Degloor Road')).toBe('Degloor Road')
    expect(cleanCitizenIssueStatement('Hey सहायक, electric pole fell in street')).toBe(
      'Electric pole fell in street',
    )
  })

  it('extracts location & urgency in Marathi draft, asks focused questions, and creates NO ticket before explicit confirmation', async () => {
    vi.spyOn(aiCaseApi, 'prepareCaseDraft').mockResolvedValue({
      draft_id: 'draft-mr-01',
      citizen_user_id: 'cit-1',
      language_code: 'mr',
      title: 'वीज खांब कोसळल्याने गंभीर धोका',
      description: 'आमच्या देगलूर रोड, नांदेड भागात वीज खांब पडला आहे.',
      suggested_category_id: 'C010',
      suggested_priority: 'CRITICAL',
      location: {
        broad_locality: 'देगलूर रोड',
        broad_taluka: 'Nanded',
        address_text: 'देगलूर रोड, Nanded',
        citizen_confirmed: false,
      },
      evidence_ids: [],
      evidence_summaries: [],
      missing_info_prompts: ['ही समस्या कधीपासून सुरू झाली आणि किती दिवसांपासून आहे?'],
      field_states: { title: 'suggested' },
      requires_explicit_submission: true,
      is_submitted: false,
    })

    const submitSpy = vi.spyOn(aiCaseApi, 'submitCaseDraftExplicitly').mockResolvedValue({
      draft_id: 'draft-mr-01',
      grievance_id: '11111111-1111-4111-8111-111111111111',
      grievance_reference: 'LS-2026-MR010101',
      status: 'SUBMITTED',
    })

    const updateSpy = vi.spyOn(aiCaseApi, 'updateCaseDraftField').mockResolvedValue({
      draft_id: 'draft-mr-01',
      citizen_user_id: 'cit-1',
      language_code: 'mr',
      title: 'वीज खांब कोसळल्याने गंभीर धोका',
      description: 'Updated formal description for Degloor Road hazard.',
      suggested_category_id: 'C010',
      suggested_priority: 'CRITICAL',
      location: {
        broad_locality: 'देगलूर रोड',
        broad_taluka: 'Nanded',
        address_text: 'देगलूर रोड, Nanded',
        citizen_confirmed: false,
      },
      evidence_ids: [],
      evidence_summaries: [],
      missing_info_prompts: ['ही समस्या कधीपासून सुरू झाली आणि किती दिवसांपासून आहे?'],
      field_states: { title: 'suggested', description: 'edited' },
      requires_explicit_submission: true,
      is_submitted: false,
    })

    render(
      <LocaleProvider>
        <ConversationalDraftStudio />
      </LocaleProvider>,
    )

    fireEvent.change(screen.getByLabelText(/Describe Your Issue/i), {
      target: { value: 'आमच्या देगलूर रोड, नांदेड भागात वीज खांब पडला आहे, looks good' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Prepare AI Draft/i }))

    await waitFor(() => {
      expect(screen.getByDisplayValue('वीज खांब कोसळल्याने गंभीर धोका')).toBeInTheDocument()
    })

    expect(screen.getByText('CRITICAL')).toBeInTheDocument()
    expect(screen.getByText('mr')).toBeInTheDocument()
    expect(
      screen.getByText(/Drafts never create tickets until you click Confirm & Submit\./),
    ).toBeInTheDocument()
    expect(screen.getByDisplayValue('देगलूर रोड')).toBeInTheDocument()
    expect(
      screen.getByText('ही समस्या कधीपासून सुरू झाली आणि किती दिवसांपासून आहे?'),
    ).toBeInTheDocument()
    expect(submitSpy).not.toHaveBeenCalled()

    fireEvent.change(screen.getByLabelText('Description'), {
      target: { value: 'Updated formal description for Degloor Road hazard.' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save Description' }))
    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith(
        'draft-mr-01',
        'description',
        'edited',
        'Updated formal description for Degloor Road hazard.',
      )
    })

    fireEvent.click(screen.getByRole('button', { name: /Confirm & Submit Grievance/i }))

    await waitFor(() => {
      expect(submitSpy).toHaveBeenCalledTimes(1)
    })
    expect(screen.getByText(/LS-2026-MR010101/)).toBeInTheDocument()
  })
})
