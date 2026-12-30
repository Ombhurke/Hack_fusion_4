import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { CivicRightsPanel } from './CivicRightsPanel'

const mockResponse = {
  summary_paragraph:
    'Road potholes fall under the Maharashtra Municipal Corporations Act, 1949 and Article 21.',
  locale: 'en',
  laws_cited: [
    {
      act_name: 'Maharashtra Municipal Corporations Act, 1949',
      article_or_section: 'Obligatory duty to maintain public streets',
      authority: 'Official statutory reference',
    },
  ],
  key_rights: ['Right to time-bound response under the department SLA.'],
  things_to_know: ['Keep dated photos of the pothole.'],
  sources: [
    {
      title: 'India Code',
      url: 'https://www.indiacode.nic.in/',
      domain: 'www.indiacode.nic.in',
      fetched_via: 'olostep',
    },
  ],
  source_mode: 'olostep_live',
  olostep_invoked: true,
  llm_synthesized: true,
  privacy_query_used: 'Maharashtra Municipal Corporations Act pothole',
  disclaimer: 'General civic-rights awareness based on official statutes — not formal legal advice.',
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('CivicRightsPanel', () => {
  it('waits for user click before calling API and renders localized result', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify(mockResponse), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )

    render(
      <LocaleProvider>
        <CivicRightsPanel
          report={{
            title: 'Big pothole on Station Road',
            category_id: 'C001',
            category_name: 'Roads and Infrastructure',
            subcategory: 'Potholes / damaged roads',
            sla_days: 5,
          }}
        />
      </LocaleProvider>,
    )

    expect(
      screen.getByText('Want to know your rights and civic laws for this grievance?'),
    ).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Know your rights' }))

    await waitFor(() => {
      expect(screen.getByText(mockResponse.summary_paragraph)).toBeInTheDocument()
    })

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(screen.getByText('Official web lookup (Olostep)')).toBeInTheDocument()
    expect(screen.getByText('Maharashtra Municipal Corporations Act, 1949')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'www.indiacode.nic.in' })).toHaveAttribute(
      'href',
      'https://www.indiacode.nic.in/',
    )
  })

  it('shows error state and retry action on failure', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: 'Service busy' }), { status: 503 }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify(mockResponse), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )

    render(
      <LocaleProvider>
        <CivicRightsPanel
          report={{
            title: 'Water leakage',
            category_id: 'C003',
          }}
        />
      </LocaleProvider>,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Know your rights' }))

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Service busy')
    })

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    await waitFor(() => {
      expect(screen.getByText(mockResponse.summary_paragraph)).toBeInTheDocument()
    })
  })
})
