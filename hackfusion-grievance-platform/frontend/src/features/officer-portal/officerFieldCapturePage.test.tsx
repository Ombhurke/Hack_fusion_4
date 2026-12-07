import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as officerDashboardApi from '../officer-dashboard/api'
import * as loksunoApi from '../../services/loksunoApi'
import { OfficerFieldCapturePage } from './OfficerFieldCapturePage'

const OFFICER_ID = '11111111-1111-4111-8111-111111111111'
const DEPT_WATER = '22222222-2222-4222-8222-222222222222'
const DEPT_ROADS = '33333333-3333-4333-8333-333333333333'
const JUR_NANDED = '44444444-4444-4444-8444-444444444444'

describe('OfficerFieldCapturePage live catalogue & fail-closed context', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    localStorage.clear()
  })

  it('loads real scoped categories and jurisdictions instead of hardcoded constants', async () => {
    vi.spyOn(officerDashboardApi, 'fetchOfficerContext').mockResolvedValue({
      user_id: OFFICER_ID,
      display_name: 'Officer Kale',
      email: 'officer.kale@nanded.gov.in',
      primary_role: 'officer',
      assignments: [
        {
          assignment_id: '55555555-5555-4555-8555-555555555555',
          role: 'officer',
          department_id: DEPT_WATER,
          department_code: 'DEPT-WATER',
          department_name: 'Water Supply',
          jurisdiction_id: JUR_NANDED,
          jurisdiction_name: 'Nanded',
          is_active: true,
        },
      ],
      assigned_open_count: 1,
      assigned_overdue_count: 0,
    })

    vi.spyOn(loksunoApi, 'fetchCategoryCatalog').mockResolvedValue([
      {
        category_id: 'CAT-WATER-01',
        category_name: 'Water Supply',
        subcategory: 'Pipeline Leakage',
        responsible_department_id: DEPT_WATER,
        responsible_department_code: 'DEPT-WATER',
        responsible_department_name: 'Water Supply',
        sla_days: 3,
        default_priority: 'HIGH',
        sensitive: false,
        identity_hiding: false,
      },
      {
        category_id: 'CAT-ROADS-01',
        category_name: 'Roads & Bridges',
        subcategory: 'Potholes',
        responsible_department_id: DEPT_ROADS,
        responsible_department_code: 'DEPT-ROADS',
        responsible_department_name: 'Roads & Bridges',
        sla_days: 5,
        default_priority: 'MEDIUM',
        sensitive: false,
        identity_hiding: false,
      },
    ])

    vi.spyOn(loksunoApi, 'fetchJurisdictionCatalog').mockResolvedValue([
      {
        id: JUR_NANDED,
        jurisdiction_code: 'NANDED-NORTH',
        name: 'Nanded North',
        jurisdiction_level: 'TALUKA',
      },
    ])

    render(<OfficerFieldCapturePage />)

    await waitFor(() => {
      expect(screen.getByRole('option', { name: /Water Supply — Pipeline Leakage/i })).toBeInTheDocument()
    })
    // Out-of-department category must be filtered out for officer scope
    expect(screen.queryByRole('option', { name: /Roads & Bridges/i })).not.toBeInTheDocument()
    expect(screen.getByRole('option', { name: /Nanded North/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Save to Offline Field Queue/i })).toBeEnabled()
  })

  it('fails closed when officer context cannot be loaded', async () => {
    vi.spyOn(officerDashboardApi, 'fetchOfficerContext').mockRejectedValue(
      new Error('Active officer session required'),
    )
    vi.spyOn(loksunoApi, 'fetchCategoryCatalog').mockResolvedValue([])
    vi.spyOn(loksunoApi, 'fetchJurisdictionCatalog').mockResolvedValue([])

    render(<OfficerFieldCapturePage />)

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(/Active officer session required/i)
    })
    expect(screen.getByRole('button', { name: /Save to Offline Field Queue/i })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: /Save to Offline Field Queue/i }))
    expect(screen.getByText(/No offline field captures queued/i)).toBeInTheDocument()
  })
})
