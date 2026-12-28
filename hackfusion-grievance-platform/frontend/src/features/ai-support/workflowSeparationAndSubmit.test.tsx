import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as loksunoApi from '../../services/loksunoApi'
import { DraftReviewSubmitCard } from './DraftReviewSubmitCard'
import { inferQuickReplyOptions } from './SupportMessageBubbleList'
import type { AgentDraftFlowState, ChatEntry } from './supportCompanionTypes'
import { navigateSpa } from './tourEngine'

vi.mock('./tourEngine', () => ({
  navigateSpa: vi.fn(),
}))

function makeFlow(overrides: Partial<AgentDraftFlowState> = {}): AgentDraftFlowState {
  return {
    step: 'reviewing_draft',
    title: 'Broken streetlight near Main Square',
    description: 'Streetlight pole #14 has not worked for 3 days.',
    categoryName: 'Electricity',
    categoryId: 'C007',
    categoryHint: 'Streetlight not working',
    departmentHint: 'Electrical Department',
    jurisdictionId: '00000000-0000-4000-8000-000000000201',
    talukaName: 'Nagpur Urban',
    locality: 'Nandanvan, Nagpur',
    incidentDate: '2026-12-25',
    incidentDuration: 'days_1_7',
    desiredOutcome: 'Immediate repair',
    gpsLocation: null,
    stagedFiles: [],
    photoError: null,
    categories: [
      {
        category_id: 'C007',
        category_name: 'Electricity',
        subcategory: 'Streetlight not working',
        responsible_department_id: 'D007',
        responsible_department_code: 'ELEC',
        responsible_department_name: 'Electrical Department',
        sla_days: 5,
        default_priority: 'MEDIUM',
        sensitive: false,
        identity_hiding: false,
      },
    ],
    jurisdictions: [
      {
        id: '00000000-0000-4000-8000-000000000201',
        jurisdiction_code: 'NGP-URB',
        name: 'Nagpur Urban',
        jurisdiction_level: 'TALUKA',
      },
    ],
    ...overrides,
  }
}

describe('DraftReviewSubmitCard (AI-assisted inline review & submit)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    // Make prefers-reduced-motion true so animation completes deterministically in jsdom
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: query.includes('prefers-reduced-motion'),
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }))
  })

  it('displays full draft details and never submits without explicit confirmation', () => {
    const createSpy = vi.spyOn(loksunoApi, 'createGrievance')
    render(
      <DraftReviewSubmitCard
        flow={makeFlow()}
        onUpdateFlow={vi.fn()}
        onEditInForm={vi.fn()}
      />,
    )
    expect(screen.getByText('Broken streetlight near Main Square')).toBeInTheDocument()
    expect(screen.getByText('Electrical Department')).toBeInTheDocument()
    expect(screen.getByText(/Nandanvan, Nagpur/)).toBeInTheDocument()
    expect(screen.getByText(/No files attached/i)).toBeInTheDocument()
    expect(createSpy).not.toHaveBeenCalled()
  })

  it('calls shared createGrievance + uploadGrievanceEvidence and blocks duplicate clicks', async () => {
    let resolveCreate!: (val: {
      id: string
      tracking_ref: string
      department_name: string
      attachments: []
    }) => void
    const createSpy = vi.spyOn(loksunoApi, 'createGrievance').mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveCreate = resolve as unknown as typeof resolveCreate
        }),
    )
    const uploadSpy = vi
      .spyOn(loksunoApi, 'uploadGrievanceEvidence')
      .mockResolvedValue({ id: 'att-1' } as Awaited<
        ReturnType<typeof loksunoApi.uploadGrievanceEvidence>
      >)
    const onSubmitted = vi.fn()
    const file = new File(['img'], 'pole.png', { type: 'image/png' })

    render(
      <DraftReviewSubmitCard
        flow={makeFlow({ stagedFiles: [file] })}
        onUpdateFlow={vi.fn()}
        onEditInForm={vi.fn()}
        onSubmitted={onSubmitted}
      />,
    )

    const submitBtn = screen.getByRole('button', { name: 'Confirm and Submit Grievance' })
    fireEvent.click(submitBtn)
    fireEvent.click(submitBtn)

    expect(createSpy).toHaveBeenCalledTimes(1)
    expect(createSpy.mock.calls[0]?.[1]).toMatch(/^ai_/)

    resolveCreate({
      id: 'g-123',
      tracking_ref: 'LS-2026-ABC123',
      department_name: 'Electrical Department',
      attachments: [],
    })

    await waitFor(() => {
      expect(uploadSpy).toHaveBeenCalledWith('g-123', file)
      expect(onSubmitted).toHaveBeenCalledTimes(1)
    })
  })

  it('shows real error and NEVER shows success animation on API failure', async () => {
    vi.spyOn(loksunoApi, 'createGrievance').mockRejectedValue(
      new loksunoApi.LokSunoApiError(500, 'Database unavailable'),
    )
    render(
      <DraftReviewSubmitCard
        flow={makeFlow()}
        onUpdateFlow={vi.fn()}
        onEditInForm={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Confirm and Submit Grievance' }))

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Database unavailable')
    })
    expect(screen.queryByTestId('submission-success-animation')).not.toBeInTheDocument()
  })

  it('only opens manual form when user explicitly clicks Edit grievance', () => {
    const onEditInForm = vi.fn()
    const flow = makeFlow()
    render(
      <DraftReviewSubmitCard
        flow={flow}
        onUpdateFlow={vi.fn()}
        onEditInForm={onEditInForm}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Edit grievance' }))
    expect(onEditInForm).toHaveBeenCalledWith(flow)
  })

  it('rejects invalid tracking_ref without showing success animation or navigating', async () => {
    vi.spyOn(loksunoApi, 'createGrievance').mockResolvedValue({
      id: 'g-bad',
      tracking_ref: '',
      department_name: 'Electrical Department',
      attachments: [],
    } as unknown as Awaited<ReturnType<typeof loksunoApi.createGrievance>>)

    render(
      <DraftReviewSubmitCard
        flow={makeFlow()}
        onUpdateFlow={vi.fn()}
        onEditInForm={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Confirm and Submit Grievance' }))

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(/valid grievance tracking ID/i)
    })
    expect(screen.queryByTestId('submission-success-animation')).not.toBeInTheDocument()
    expect(navigateSpa).not.toHaveBeenCalled()
  })

  it('navigates to /portal/grievances/{tracking_ref} after valid LS- tracking ID', async () => {
    vi.spyOn(loksunoApi, 'createGrievance').mockResolvedValue({
      id: 'g-ok',
      tracking_ref: 'LS-2026-XYZ789',
      department_name: 'Electrical Department',
      attachments: [],
    } as unknown as Awaited<ReturnType<typeof loksunoApi.createGrievance>>)

    render(
      <DraftReviewSubmitCard
        flow={makeFlow()}
        onUpdateFlow={vi.fn()}
        onEditInForm={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Confirm and Submit Grievance' }))

    await waitFor(() => {
      expect(navigateSpa).toHaveBeenCalledWith('/portal/grievances/LS-2026-XYZ789')
    })
  })
})

describe('inferQuickReplyOptions (strict Sahayak step order)', () => {
  const msg = (role: 'citizen' | 'assistant', content: string): ChatEntry => ({
    id: `${role}-${content.slice(0, 8)}`,
    role,
    content,
  })

  it('returns no subtype/duration chips before location is provided', () => {
    const prompt =
      'Please specify whether the streetlight is not working or exposed wire, where it is located, and how long it has been happening?'
    expect(inferQuickReplyOptions(prompt, [msg('citizen', 'electricity issue')], false)).toEqual([])
  })

  it('shows subtype chips after location is provided and skips them once answered', () => {
    const afterLocHistory = [
      msg('citizen', 'electricity issue'),
      msg('citizen', 'The issue is located at: Nandanvan, Nagpur'),
    ]
    const prompt =
      'Which electricity issue is it (streetlight not working or exposed wire), when did it start, and what resolution do you want?'
    expect(inferQuickReplyOptions(prompt, afterLocHistory, true)).toEqual([
      'Streetlight not working',
      'Exposed electrical wire / hazard',
      'Frequent power cut',
      'Other',
    ])

    const afterSubtypeHistory = [
      ...afterLocHistory,
      msg('citizen', 'Streetlight not working'),
    ]
    expect(inferQuickReplyOptions(prompt, afterSubtypeHistory, true)).toEqual([
      'Started today',
      '2–3 days',
      'About a week',
      'More than 2 weeks',
    ])

    const afterDurationHistory = [
      ...afterSubtypeHistory,
      msg('citizen', '2–3 days'),
    ]
    expect(
      inferQuickReplyOptions(
        'What specific repair or resolution would you like for this issue?',
        afterDurationHistory,
        true,
      ),
    ).toEqual(['Immediate repair', 'Site inspection', 'Clean / clear the area', 'Other'])
  })
})
