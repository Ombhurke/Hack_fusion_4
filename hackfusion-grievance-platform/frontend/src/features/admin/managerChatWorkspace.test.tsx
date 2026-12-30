import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ManagerChatWorkspace } from './ManagerChatWorkspace'

const mockFetch = vi.fn()
vi.mock('../sharedAuthFetch', () => ({
  featureAuthFetch: (...args: unknown[]) => mockFetch(...args),
}))

describe('ManagerChatWorkspace', () => {
  beforeEach(() => {
    mockFetch.mockReset()
    window.sessionStorage.clear()
  })

  it('restores persisted session, renders tool trace, disambiguates and opens proposal review', async () => {
    const onOpenProposal = vi.fn()
    const onProposalsChanged = vi.fn()

    mockFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === '/officer/operations/manager/chat/sessions' && (!init?.method || init.method === 'GET')) {
        return new Response(
          JSON.stringify({
            items: [
              {
                session_id: 'sess-1',
                title: 'D002 session',
                selected_department_id: 'dept-d002',
                message_count: 2,
                created_at: '2026-12-30T00:00:00Z',
                updated_at: '2026-12-30T00:05:00Z',
              },
            ],
            total: 1,
          }),
          { status: 200 },
        )
      }
      if (path === '/officer/operations/manager/chat/tools') {
        return new Response(
          JSON.stringify({
            tools: [
              {
                name: 'employees.edit_proposal',
                group: 'employee',
                mode: 'proposal_only',
                description: 'Edit single department proposal safely.',
              },
            ],
          }),
          { status: 200 },
        )
      }
      if (path === '/officer/operations/manager/chat/sessions/sess-1') {
        return new Response(
          JSON.stringify({
            session_id: 'sess-1',
            selected_department_id: 'dept-d002',
            messages: [
              {
                turn_id: 'turn-1',
                role: 'user',
                content: 'Update D002 timeout to 120s.',
              },
              {
                turn_id: 'turn-1',
                role: 'assistant',
                status: 'needs_clarification',
                content: 'Prepared DIFF proposal for D002 v2. Also confirm which cell if needed.',
                referenced_proposal_ids: ['prop-d002-1234'],
                ambiguous_candidates: [
                  {
                    department_id: 'dept-d021',
                    source_department_id: 'D021',
                    department_name: 'Road Inspection Cell',
                  },
                ],
                model_method: 'model:google_gemini/gemini-2.5-flash',
              },
            ],
            tool_calls: [
              {
                turn_id: 'turn-1',
                call_id: 'call-1',
                tool_name: 'employees.edit_proposal',
                outcome: 'SUCCEEDED',
                duration_ms: 42,
                source_refs: ['app.execution_events:prop-d002-1234'],
              },
            ],
            referenced_proposal_ids: ['prop-d002-1234'],
          }),
          { status: 200 },
        )
      }
      return new Response(JSON.stringify({}), { status: 200 })
    })

    render(
      <ManagerChatWorkspace
        departments={[
          {
            department_id: 'dept-d002',
            source_department_id: 'D002',
            department_name: 'Water Supply Department',
            action: 'DIFF',
            taluka_scope_count: 16,
            base_category_ids: ['C003', 'C005'],
            local_rule_override_count: 8,
            previous_revision: 1,
            knowledge_memory: {
              knowledge_status: 'unconfigured',
              knowledge_sources: [],
              memory_total: 0,
              memory_approved: 0,
              memory_pending: 0,
            },
            communication_bindings: {
              gmail_mailbox_status: 'unconfigured',
              field_contacts_status: 'unconfigured',
              field_contacts_count: 0,
              whatsapp_channel_status: 'unconfigured_or_disabled',
              template_status: 'unconfigured',
            },
          },
        ]}
        proposals={[
          {
            proposal_id: 'prop-d002-1234',
            proposal_version: 2,
            content_sha256: 'abcdef1234567890',
            action: 'DIFF',
            status: 'PENDING',
            department_id: 'dept-d002',
            source_department_id: 'D002',
            department_name: 'Water Supply Department',
            manual_edited: true,
          },
        ]}
        policyVersion="V4"
        onOpenProposal={onOpenProposal}
        onProposalsChanged={onProposalsChanged}
      />,
    )

    await waitFor(() => {
      expect(screen.getByText(/Prepared DIFF proposal for D002 v2/)).toBeInTheDocument()
    })

    expect(screen.getByText('Live v1')).toBeInTheDocument()
    expect(screen.getAllByText('unconfigured').length).toBeGreaterThanOrEqual(2)
    expect(screen.getByText('disabled')).toBeInTheDocument()
    expect(screen.getAllByText('employees.edit_proposal').length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText('D021 — Road Inspection Cell')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Review & Edit/i }))
    expect(onOpenProposal).toHaveBeenCalledWith('prop-d002-1234')
  })
})
