import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { SupervisorAiDashboard } from './SupervisorAiDashboard'
import type { SupervisorOperationsDashboard } from './contracts'

describe('B10 SupervisorAiDashboard', () => {
  it('renders B09 metrics and privacy-suppressed 21-day geo cells', () => {
    const dashboard: SupervisorOperationsDashboard = {
      case_ai_metrics: {
        domain: 'case_operations',
        total_tool_events: 10,
        ai_prepared_drafts: 4,
        explicitly_submitted_drafts: 2,
        evidence_analyses_count: 3,
        triage_recommendations_count: 4,
        related_incident_checks_count: 1,
        copilot_briefs_count: 2,
        sla_followup_recommendations_count: 1,
        resolution_verifications_count: 1,
        denied_or_blocked_count: 0,
        error_count: 0,
        average_latency_ms: 12,
        official_case_decisions_by_ai: 0,
      },
      geo_cells: [
        {
          zone_code: 'Z-LOW',
          zone_name: 'Low Count Ward',
          map_state: 'grey',
          display_count: null,
          suppressed_for_privacy: true,
          data_source_type: 'operational',
          geometry_source: 'verified_catalogue_only',
        },
        {
          zone_code: 'Z-RED',
          zone_name: 'Station Road Zone',
          map_state: 'red',
          display_count: 8,
          suppressed_for_privacy: false,
          data_source_type: 'operational',
          geometry_source: 'verified_catalogue_only',
        },
      ],
      suppressed_cells_count: 1,
      privacy_min_threshold: 5,
      combined_a_b_notice: 'B-owned metrics only.',
    }

    render(
      <LocaleProvider>
        <SupervisorAiDashboard dashboard={dashboard} />
      </LocaleProvider>,
    )

    expect(screen.getByText('Supervisor Case-Operation AI Dashboard')).toBeInTheDocument()
    expect(screen.getByText('Station Road Zone')).toBeInTheDocument()
    expect(screen.getByText(/Suppressed for privacy/i)).toBeInTheDocument()
  })
})
