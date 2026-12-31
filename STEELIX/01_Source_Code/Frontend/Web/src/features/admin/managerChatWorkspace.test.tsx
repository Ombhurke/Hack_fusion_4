import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ManagerChatWorkspace } from './ManagerChatWorkspace'

const mockFetch = vi.fn()
vi.mock('../sharedAuthFetch', () => ({
  featureAuthFetch: (...args: unknown[]) => mockFetch(...args),
}))

describe('ManagerChatWorkspace (architect redesign)', () => {
  beforeEach(() => {
    mockFetch.mockReset()
    window.sessionStorage.clear()
  })

  it('has no manual dropdown, uses collapsible history, expandable tool summary, context chip, and optional preview panel', async () => {
    const onOpenProposal = vi.fn()
    const onProposalsChanged = vi.fn()
    const onSwitchToBatch = vi.fn()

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
                arguments: { department: 'D002', timeout_seconds: 120 },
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
        onSwitchToBatch={onSwitchToBatch}
      />,
    )

    await waitFor(() => {
      expect(screen.getByText(/Prepared DIFF proposal for D002 v2/)).toBeInTheDocument()
    })

    // Manual dropdown & old subtitle removed completely.
    expect(screen.queryByLabelText(/Selected employee/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Generates validated drafts/i)).not.toBeInTheDocument()

    // Unobtrusive context chip rendered automatically from resolved session state.
    expect(screen.getByTestId('active-context-chip')).toHaveTextContent('D002')
    expect(screen.getByTestId('active-context-chip')).toHaveTextContent('Water Supply Department')

    // Detailed tool logs hidden behind collapsed per-message summary until expanded.
    expect(screen.queryByText(/app\.execution_events:prop-d002-1234/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /1 tool · employees\.edit_proposal/i }))
    expect(screen.getByText(/app\.execution_events:prop-d002-1234/)).toBeInTheDocument()

    // Collapsible left chat history sidebar.
    expect(screen.getByLabelText('Conversation history')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Collapse chat history' }))
    expect(screen.queryByLabelText('Conversation history')).not.toBeInTheDocument()

    // Right preview panel shown because a relevant proposal exists, opens 5-tab drawer.
    expect(screen.getByLabelText('Preview panel')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Review & Edit/i }))
    expect(onOpenProposal).toHaveBeenCalledWith('prop-d002-1234')

    // Preview panel can be dismissed cleanly.
    fireEvent.click(screen.getByRole('button', { name: 'Close preview panel' }))
    expect(screen.queryByLabelText('Preview panel')).not.toBeInTheDocument()

    // Batch admin switch works separately.
    fireEvent.click(screen.getByRole('button', { name: 'Batch admin' }))
    expect(onSwitchToBatch).toHaveBeenCalledTimes(1)
  })

  it('hides right-side preview panel when no relevant proposal or report exists', async () => {
    mockFetch.mockImplementation(async (path: string) => {
      if (path === '/officer/operations/manager/chat/sessions') {
        return new Response(JSON.stringify({ items: [], total: 0 }), { status: 200 })
      }
      if (path === '/officer/operations/manager/chat/tools') {
        return new Response(JSON.stringify({ tools: [] }), { status: 200 })
      }
      return new Response(JSON.stringify({}), { status: 200 })
    })

    render(
      <ManagerChatWorkspace
        departments={[]}
        proposals={[]}
        policyVersion="V4"
        onOpenProposal={vi.fn()}
        onProposalsChanged={vi.fn()}
        onSwitchToBatch={vi.fn()}
      />,
    )

    await waitFor(() => {
      expect(screen.getByText('What would you like to manage?')).toBeInTheDocument()
    })
    expect(screen.queryByLabelText('Preview panel')).not.toBeInTheDocument()
    expect(screen.queryByTestId('active-context-chip')).not.toBeInTheDocument()
  })
})
