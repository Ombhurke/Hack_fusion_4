import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { setAuthClientForTests } from '../../services/authService'
import type { ExecutionEventItem } from '../department-ai/types'
import { SlaEscalationPanel } from '../sla-escalation/SlaEscalationPanel'
import { SlaBreakdownCard } from '../sla-monitoring/SlaBreakdownCard'
import { B6EventFeedPanel } from './B6EventFeedPanel'
import {
  adaptExecutionEventsToB6,
  filterB6EventsByAuthority,
  scrubB6Summary,
} from './b6OperationalEvents'
import { OperationalPolicySummaryCard } from './OperationalPolicySummaryCard'
import { OfficerQueueCard } from './OfficerQueueCard'

afterEach(() => {
  cleanup()
  setAuthClientForTests(null)
  vi.restoreAllMocks()
})

describe('D3 Day 4 Officer Workspace, Policy, SLA Risk & B6 Events', () => {
  it('separates B6 public vs restricted events and scrubs PII/secrets', () => {
    const cleaned = scrubB6Summary(
      'Notify citizen@example.org at 9876543210 ref 123456789012 Bearer abcdefghijklmnopqrstuvwx',
    )
    expect(cleaned).not.toContain('citizen@example.org')
    expect(cleaned).not.toContain('9876543210')
    expect(cleaned).not.toContain('123456789012')
    expect(cleaned).toContain('[redacted-email]')
    expect(cleaned).toContain('[redacted-phone]')
    expect(cleaned).toContain('[redacted-id]')

    const raw: ExecutionEventItem[] = [
      {
        seq_id: 1,
        event_type: 'tool.executed',
        safe_payload: {
          run_id: 'run-1',
          correlation_id: 'corr-1',
          safe_summary: 'Retrieved historical precedent',
          tool_outcome: 'SUCCEEDED',
          visibility: 'public',
        },
        occurred_at: '2026-12-21T10:00:00Z',
      },
      {
        seq_id: 2,
        event_type: 'policy.denied',
        safe_payload: {
          run_id: 'run-1',
          correlation_id: 'corr-1',
          safe_summary: 'Sensitive auto-close blocked for 9876543210',
          tool_outcome: 'DENIED',
          visibility: 'restricted',
        },
        occurred_at: '2026-12-21T10:01:00Z',
      },
    ]

    const adapted = adaptExecutionEventsToB6(raw)
    expect(adapted).toHaveLength(2)
    expect(adapted[1].safe_summary).not.toContain('9876543210')
    expect(filterB6EventsByAuthority(adapted, { canViewRestricted: false })).toHaveLength(1)
    expect(filterB6EventsByAuthority(adapted, { canViewRestricted: true })).toHaveLength(2)

    render(
      <LocaleProvider>
        <B6EventFeedPanel events={adapted} canViewRestricted={false} isFixturePreview />
      </LocaleProvider>,
    )
    expect(screen.getByText('Test Fixture Mode')).toBeInTheDocument()
    expect(screen.getByTestId('b6-event-1')).toBeInTheDocument()
    expect(screen.queryByTestId('b6-event-2')).not.toBeInTheDocument()
  })

  it('shows honest non-fabricated AI confidence/sentiment and policy/risk badges', () => {
    render(
      <OperationalPolicySummaryCard
        data={{
          policyOutcome: 'REQUIRES_SUPERVISOR_REVIEW',
          policyRuleCode: 'SENSITIVE_AUTO_CLOSE_FORBIDDEN',
          policyReviewReason: 'Sensitive grievances require supervisor review.',
          accountableQueue: 'SENSITIVE_REVIEW_QUEUE',
          isSensitive: true,
          identityHiding: true,
          assignedOfficerId: null,
          slaRiskLevel: 'AT_RISK',
          slaRiskBasis: 'historical_and_age',
          slaRiskExplanation: 'Statistical estimate (not ML): p75 exceeds SLA window.',
          hasActiveDispute: true,
          aiConfidence: null,
          aiSentiment: null,
        }}
      />,
    )

    expect(screen.getByText('Sensitive — Human Review')).toBeInTheDocument()
    expect(screen.getByText('Identity Hidden')).toBeInTheDocument()
    expect(screen.getByText('Active Dispute Pending')).toBeInTheDocument()
    expect(screen.getByText('SENSITIVE_AUTO_CLOSE_FORBIDDEN')).toBeInTheDocument()
    expect(screen.getAllByText('Not supplied by upstream AI')).toHaveLength(2)
  })

  it('renders optional policy, SLA risk, confidence & sentiment on queue card only when present', () => {
    render(
      <LocaleProvider>
        <ul>
          <OfficerQueueCard
            item={{
              id: 'case-1',
              tracking_ref: 'LS-2026-D401',
              title: 'Streetlight outage',
              public_summary: 'Dark road crossing',
              category_id: 'CAT-1',
              category_name: 'Electrical',
              subcategory: 'Streetlight',
              department_id: 'dept-1',
              department_name: 'Electrical',
              jurisdiction_id: 'jur-1',
              taluka_name: 'Nanded',
              locality: 'Ward 2',
              canonical_status: 'ASSIGNED',
              status_label: 'Assigned',
              priority: 'HIGH',
              sla_due_at: '2026-12-25T10:00:00Z',
              assigned_officer_id: null,
              is_assigned_to_me: false,
              is_sensitive: true,
              identity_hiding: true,
              sla_risk_level: 'AT_RISK',
              policy_rule_code: 'SENSITIVE_HUMAN_REVIEW_REQUIRED',
              ai_confidence: 0.91,
              ai_sentiment: 'urgent',
              created_at: '2026-12-20T10:00:00Z',
              updated_at: '2026-12-21T10:00:00Z',
            }}
            onOpenCase={vi.fn()}
          />
        </ul>
      </LocaleProvider>,
    )

    expect(screen.getByText('Identity Hidden')).toBeInTheDocument()
    expect(screen.getByText('SLA: AT_RISK')).toBeInTheDocument()
    expect(screen.getByText('AI Conf: 91%')).toBeInTheDocument()
    expect(screen.getByText('Sentiment: urgent')).toBeInTheDocument()
    expect(screen.getByText('SENSITIVE_HUMAN_REVIEW_REQUIRED')).toBeInTheDocument()
  })

  it('renders statistical SLA risk forecast and deduplicated escalation badge', async () => {
    setAuthClientForTests({
      signInWithOtp: vi.fn(),
      getSession: vi.fn().mockResolvedValue({
        data: {
          session: {
            access_token: 'mock-token',
            user: { id: 'u1', email: 'sup@nanded.gov.in' },
          },
        },
        error: null,
      }),
      signOut: vi.fn(),
      onAuthStateChange: vi.fn().mockReturnValue({ data: { subscription: { unsubscribe: vi.fn() } } }),
      exchangeCodeForSession: vi.fn(),
      verifyOtp: vi.fn(),
    })

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/sla')) {
        return new Response(
          JSON.stringify({
            grievance_id: 'g1',
            tracking_ref: 'LS-2026-SLA1',
            canonical_status: 'IN_PROGRESS',
            priority: 'HIGH',
            sla_days: 3,
            timezone: 'Asia/Kolkata',
            calendar_version: 'DEFAULT-IST-V1',
            is_24x7_exempt: false,
            working_days: [1, 2, 3, 4, 5],
            holidays_skipped: [],
            non_working_days_skipped: 0,
            sla_due_at: '2026-12-25T10:00:00Z',
            critical_ack_due_at: null,
            sla_health: 'ON_TRACK',
            remaining_hours: 48,
            risk_prediction: {
              risk_level: 'AT_RISK',
              basis: 'historical_and_age',
              sample_size: 12,
              median_resolution_hours: 82,
              p75_resolution_hours: 96,
              p90_resolution_hours: 110,
              case_age_hours: 24,
              remaining_hours: 48,
              sla_window_hours: 72,
              projected_total_hours: 96,
              estimated_breach_ratio: 1.33,
              is_ml_model: false,
              explanation: 'Statistical estimate (not ML): p75 96.0h vs 72.0h SLA window.',
            },
          }),
          { status: 200 },
        )
      }
      return new Response(
        JSON.stringify({
          evaluation_mode: 'persisted',
          total: 1,
          items: [
            {
              grievance_id: 'g1',
              tracking_ref: 'LS-2026-SLA1',
              title: 'Delayed water pipeline fix',
              canonical_status: 'IN_PROGRESS',
              priority: 'HIGH',
              department_id: 'd1',
              department_name: 'Water Supply',
              assigned_officer_id: 'o1',
              sla_due_at: '2026-12-25T10:00:00Z',
              critical_ack_due_at: null,
              escalation_tier: 'L1_WARNING',
              trigger_kind: 'SLA_HISTORICAL_AT_RISK',
              hours_remaining: 48,
              already_notified: true,
              risk_level: 'AT_RISK',
              historical_sample_size: 12,
              median_resolution_hours: 82,
            },
          ],
        }),
        { status: 200 },
      )
    })

    render(
      <LocaleProvider>
        <SlaBreakdownCard grievanceRefOrId="LS-2026-SLA1" />
        <SlaEscalationPanel />
      </LocaleProvider>,
    )

    expect(await screen.findByText(/Deadline Risk Forecast \(Statistical, not ML\)/i)).toBeInTheDocument()
    expect(await screen.findByText('Alert Sent (Deduplicated)')).toBeInTheDocument()
    expect(await screen.findByText(/Trigger: SLA_HISTORICAL_AT_RISK/i)).toBeInTheDocument()
  })
})
