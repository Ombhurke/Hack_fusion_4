import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AiProposalsCard } from './AiProposalsCard'

const proposal = {
  id: 'p1', action_type: 'PROPOSE_COMMUNICATION', rationale: 'No reply from the contractor.', expected_case_version: 4, status: 'PENDING',
  expires_at: '2027-01-01T00:00:00Z', action_payload: { subject: 'Reminder', body_text: 'Please confirm the visit.' },
}
const server = (decided: unknown, status = 200) => vi.spyOn(globalThis, 'fetch').mockImplementation(async (_url, init) =>
  new Response(JSON.stringify(init?.method === 'POST' ? decided : [proposal]), { status: init?.method === 'POST' ? status : 200 }))
const show = () => { const done = vi.fn(); render(<AiProposalsCard grievanceId="g1" refreshToken={0} onDecided={done} />); return done }
const approve = async () => {
  fireEvent.change(await screen.findByLabelText('Note for the record'), { target: { value: 'Checked' } })
  fireEvent.click(screen.getByRole('button', { name: 'Approve' }))
}

describe('AI proposals', () => {
  afterEach(() => { cleanup(); vi.restoreAllMocks() })

  it('shows the exact message and sends nothing until a person approves', async () => {
    const calls = server({ approval: { status: 'EXECUTED', execution_result: {} }, execution_performed: true })
    const done = show()
    expect(await screen.findByText('Please confirm the visit.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Write a short note')
    expect(calls.mock.calls.every(([, init]) => init?.method !== 'POST')).toBe(true)
    await approve()
    await waitFor(() => expect(done).toHaveBeenCalledTimes(1))
    const sent = calls.mock.calls.find(([, init]) => init?.method === 'POST')
    expect(JSON.parse(String(sent?.[1]?.body))).toEqual({ decision: 'approve', decision_note: 'Checked', expected_case_version: 4 })
    expect(screen.getByRole('status')).toHaveTextContent('carried out')
  })
  it('does not claim that a blocked message was sent', async () => {
    server({ approval: { status: 'APPROVED', execution_result: null }, execution_performed: false })
    show()
    await approve()
    expect(await screen.findByRole('alert')).toHaveTextContent('not carried out')
  })
  it('keeps the proposal when the server refuses', async () => {
    server({ detail: 'Approval request has expired.' }, 409)
    const done = show()
    await approve()
    expect(await screen.findByRole('alert')).toHaveTextContent('expired')
    expect(screen.getByText('Please confirm the visit.')).toBeInTheDocument()
    expect(done).not.toHaveBeenCalled()
  })
})
