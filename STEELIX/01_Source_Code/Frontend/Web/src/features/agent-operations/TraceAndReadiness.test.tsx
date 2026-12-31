import { render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as api from './api'
import { DepartmentReadinessPanel } from './components/DepartmentReadinessPanel'
import { TracePublicationPanel } from './components/TracePublicationPanel'

describe('DepartmentReadinessPanel & TracePublicationPanel', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('renders official department readiness counts and missing requirements', async () => {
    vi.spyOn(api, 'fetchDepartmentAiReadiness').mockResolvedValueOnce({
      total_official_departments: 20,
      operational_count: 4,
      ai_scope_count: 4,
      human_operated_count: 16,
      unconfigured_count: 0,
      departments: [
        {
          department_code: 'D002',
          department_name: 'Water Supply Department',
          department_exists: true,
          ai_scope: true,
          readiness_state: 'ai_operational',
          employee_configured: true,
          employee_active: true,
          published_revision_available: true,
          operational: true,
          scope_mode: 'selected_jurisdictions',
          permitted_tool_count: 15,
          indexed_source_count: 0,
          missing_requirements: [],
        },
        {
          department_code: 'D003',
          department_name: 'Sanitation Department',
          department_exists: true,
          ai_scope: false,
          readiness_state: 'human_operated',
          employee_configured: false,
          employee_active: false,
          published_revision_available: false,
          operational: false,
          missing_requirements: [],
        },
      ],
    })

    render(<DepartmentReadinessPanel />)
    await waitFor(() => {
      expect(screen.getByText('Water Supply Department')).toBeInTheDocument()
    })
    expect(screen.getByText('AI published')).toBeInTheDocument()
    expect(screen.getByText('Selected jurisdictions only')).toBeInTheDocument()
    expect(screen.getByText('No indexed departmental guidance')).toBeInTheDocument()
    expect(screen.getByText('Human-operated')).toBeInTheDocument()
    expect(screen.getByText(/Standard Human Workflow:/i)).toBeInTheDocument()
  })

  it('lists active published traces and renders empty eligible state cleanly', async () => {
    vi.spyOn(api, 'listPublishedTraces').mockResolvedValueOnce({
      shares: [
        {
          share_token: 'tok-123',
          viewer_path: '/trace/tok-123',
          title: 'Verified water trace',
          department_name: 'Water Supply Department',
          published_at: '2026-12-22T06:00:00Z',
          expires_at: '2026-12-22T07:00:00Z',
          revoked: false,
          expired: false,
          included_events: 2,
          omitted_restricted_count: 1,
        },
      ],
    })

    render(<TracePublicationPanel workItems={[]} />)
    await waitFor(() => {
      expect(screen.getByText('Verified water trace')).toBeInTheDocument()
    })
    expect(screen.getByRole('button', { name: 'Revoke' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open viewer' })).toHaveAttribute(
      'href',
      '/trace/tok-123',
    )
  })
})
