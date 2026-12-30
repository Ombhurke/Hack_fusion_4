import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ManagerProposalDrawer, type OnboardingProposalDetail } from './ManagerProposalDrawer'

const DETAIL_FIXTURE: OnboardingProposalDetail = {
  proposal_id: '11111111-1111-1111-1111-111111111111',
  proposal_version: 1,
  content_sha256: 'abcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890',
  action: 'DIFF',
  status: 'PENDING',
  department_id: '22222222-2222-2222-2222-222222222222',
  source_department_id: 'D002',
  department_name: 'Water Supply Department',
  service_scope: 'Water supply, pipeline leakage, contamination',
  policy_version: 'V4',
  policy_snapshot_id: 'snap-v4',
  active_policy_version: 'V4',
  active_policy_snapshot_id: 'snap-v4',
  stale_policy: false,
  stale_employee_version: false,
  base_draft_version: 1,
  previous_revision: 1,
  diff_fields: ['instructions'],
  live_diff_fields: ['instructions'],
  base_category_ids: ['C004'],
  category_details: [
    {
      category_id: 'C004',
      category_name: 'Water Supply',
      subcategory: 'Irregular water supply',
      sla_days: 2,
      sensitive: false,
      identity_hiding: false,
      auto_resolution_allowed: true,
      default_priority: 'MEDIUM',
      policy_note: 'Eligible subject to original safeguards',
      required_fields: ['impact', 'landmark'],
      evidence_mode: 'officer_note',
      escalation_supervisor_hours: 12,
      escalation_senior_hours: 6,
    },
  ],
  local_rule_override_count: 1,
  local_rules_detail: [
    { category_id: 'C004', taluka_name: 'Degloor', sla_days: 2, require_review: false },
  ],
  sensitive_categories: [],
  identity_hiding_categories: [],
  taluka_scope_count: 16,
  knowledge_memory: {
    knowledge_status: 'unconfigured',
    knowledge_sources: [],
    memory_total: 1,
    memory_approved: 0,
    memory_pending: 1,
  },
  communication_bindings: {
    gmail_mailbox_status: 'unconfigured',
    gmail_mailbox_email: null,
    field_contacts_status: 'unconfigured',
    field_contacts_count: 0,
    whatsapp_channel_status: 'unconfigured_or_disabled',
    template_status: 'unconfigured',
  },
  proposed_rationale: 'Tailored deterministically from active V4 DB policy.',
  generation_method: 'deterministic_policy_engine',
  generation_error_code: null,
  current_employee_snapshot: {
    published_revision_number: 1,
    draft_version: 1,
    instructions: 'Older D002 v1 instructions.',
  },
  validation: {
    valid: true,
    publish_ready: true,
    errors: [],
    warnings: [],
    department_id: '22222222-2222-2222-2222-222222222222',
    department_name: 'Water Supply Department',
    resolved_jurisdictions: [],
    effective_prompt_preview: 'Compiled prompt preview for D002',
    effective_permissions: {
      allowed_tools: ['case.get'],
      approval_required_tools: ['status.propose'],
      denied_tools: [],
      configured_connectors: 0,
      verified_connectors: 0,
      sensitive_auto_close_blocked: true,
      sensitive_human_review_required: true,
    },
    content_sha256: 'abcdef1234567890',
  },
  draft: {
    department_id: '22222222-2222-2222-2222-222222222222',
    template_id: null,
    template_version_id: null,
    employee_name: 'Water Supply Department AI Coordinator',
    purpose: 'Coordinate D002 water supply grievances under V4.',
    instructions: 'Tailored D002 instructions with UNCONFIGURED binding notice.',
    model_provider: 'google_gemini',
    model_name: 'gemini-3.5-flash-lite',
    temperature: 0.2,
    scope_mode: 'department_all',
    jurisdiction_ids: [],
    enabled_capabilities: ['grievance_triage', 'policy_lookup'],
    tool_grants: [{ tool_name: 'case.get', permission_mode: 'allow', scope_patterns: [], constraints: {} }],
    connector_bindings: [],
    operational_limits: {
      max_steps_per_run: 8,
      max_tool_calls_per_run: 12,
      max_daily_runs: 200,
      max_tokens_per_run: 24576,
      timeout_seconds: 90,
    },
    escalation_policy: {
      approval_mode: 'strict_human_approval',
      require_human_approval_for: ['status.propose'],
      escalation_role: 'officer',
      sla_breach_escalate_minutes: 60,
      allow_auto_close_sensitive: false,
      allow_auto_reject: false,
      bypass_human_review_on_sensitive: false,
    },
    status: 'draft',
    expected_draft_version: 1,
  },
}

const fetchMock = vi.fn()

vi.mock('../sharedAuthFetch', () => ({
  featureAuthFetch: (...args: unknown[]) => fetchMock(...args),
}))

vi.mock('../department-ai/api', () => ({
  fetchAdminAiCatalog: vi.fn().mockResolvedValue({
    providers: [
      {
        provider_id: 'google_gemini',
        display_name: 'Google Gemini',
        supported_models: ['gemini-3.5-flash-lite', 'gemini-2.5-flash'],
        allows_custom_model_id: true,
      },
    ],
    capabilities: [
      { capability_id: 'grievance_triage', label: 'Grievance Triage', description: 'Triage cases' },
      { capability_id: 'policy_lookup', label: 'Policy Lookup', description: 'Lookup policy' },
    ],
    tools: [
      {
        tool_name: 'case.get',
        display_name: 'Get Grievance Record',
        category: 'read',
        risk_tier: 'low',
        requires_human_approval: false,
        supports_scope_patterns: true,
        description: 'Read case',
        is_read_only: true,
      },
    ],
    departments: [],
    jurisdictions: [],
    category_policies: [],
  }),
}))

describe('ManagerProposalDrawer', () => {
  beforeEach(() => {
    fetchMock.mockReset()
  })

  it('loads real stored values, shows unconfigured bindings & DIFF, edits and approves with version+SHA fence', async () => {
    const onChanged = vi.fn()
    const onClose = vi.fn()
    const updatedDetail = {
      ...DETAIL_FIXTURE,
      proposal_version: 2,
      content_sha256: '9999999999999999999999999999999999999999999999999999999999999999',
      draft: {
        ...DETAIL_FIXTURE.draft,
        instructions: 'Updated instructions after review.',
      },
    }

    fetchMock.mockImplementation(async (path: string, init?: RequestInit) => {
      if (init?.method === 'PATCH') {
        return new Response(JSON.stringify(updatedDetail), { status: 200 })
      }
      if (init?.method === 'POST' && path.endsWith('/decision')) {
        return new Response(JSON.stringify({ status: 'APPROVED', published_revision: 2 }), {
          status: 200,
        })
      }
      return new Response(JSON.stringify(DETAIL_FIXTURE), { status: 200 })
    })

    render(
      <ManagerProposalDrawer
        proposalId={DETAIL_FIXTURE.proposal_id}
        onClose={onClose}
        onChanged={onChanged}
      />,
    )

    await waitFor(() => {
      expect(screen.getByDisplayValue(/Tailored D002 instructions/i)).toBeInTheDocument()
    })

    // Approve button must be disabled until explicitly confirmed
    const approveBtn = screen.getByRole('button', { name: /Approve & Publish v1/i })
    expect(approveBtn).toBeDisabled()

    // Policy & Bindings tab shows unconfigured statuses honestly
    fireEvent.click(screen.getByRole('button', { name: /Policy & Bindings/i }))
    expect(screen.getAllByText('Unconfigured').length).toBeGreaterThanOrEqual(3)

    // DIFF tab compares live D002 v1 instructions against proposed
    fireEvent.click(screen.getByRole('button', { name: /DIFF \(1\)/i }))
    expect(screen.getByText(/Older D002 v1 instructions\./i)).toBeInTheDocument()

    // Tools tab reuses AI Studio ToolSelectionCard
    fireEvent.click(screen.getByRole('button', { name: /Tools \(1\)/i }))
    expect(screen.getByText('Get Grievance Record')).toBeInTheDocument()

    // Edit instructions -> switches footer to Save & Validate Edits
    fireEvent.click(screen.getByRole('button', { name: /Configuration/i }))
    fireEvent.change(screen.getByDisplayValue(/Tailored D002 instructions/i), {
      target: { value: 'Updated instructions after review.' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Save & Validate Edits/i }))

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Approve & Publish v2/i })).toBeDisabled()
    })

    // Confirm reviewed v2 and approve with exact v2 version + SHA
    fireEvent.click(screen.getByRole('checkbox', { name: /I reviewed proposal/i }))
    fireEvent.click(screen.getByRole('button', { name: /Approve & Publish v2/i }))

    await waitFor(() => {
      expect(onClose).toHaveBeenCalledTimes(1)
    })

    const decisionCall = fetchMock.mock.calls.find(
      (c) => String(c[0]).endsWith('/decision') && (c[1] as RequestInit)?.method === 'POST',
    )
    expect(decisionCall).toBeTruthy()
    const body = JSON.parse(String((decisionCall![1] as RequestInit).body))
    expect(body.expected_proposal_version).toBe(2)
    expect(body.expected_content_sha256).toBe(updatedDetail.content_sha256)
  })
})
