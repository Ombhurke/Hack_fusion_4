import { describe, expect, it } from 'vitest'
import { deriveOfficerAiStatusMeta } from './aiStatus'

describe('deriveOfficerAiStatusMeta', () => {
  it('maps all seven canonical officer-facing AI statuses accurately', () => {
    expect(deriveOfficerAiStatusMeta('QUEUED_FOR_EMPLOYEE').label).toBe('Queued')
    expect(deriveOfficerAiStatusMeta('RUNNING').label).toBe('Investigating')
    expect(deriveOfficerAiStatusMeta('WAITING_FOR_REVIEW').label).toBe('Waiting for officer')
    expect(
      deriveOfficerAiStatusMeta('RUNNING', { hasPendingApproval: true }).label,
    ).toBe('Waiting for supervisor approval')
    expect(deriveOfficerAiStatusMeta('COMPLETED').label).toBe('AI work complete')
    expect(deriveOfficerAiStatusMeta('BLOCKED_EMPLOYEE_UNAVAILABLE').label).toBe('Blocked')
    expect(deriveOfficerAiStatusMeta('FAILED').label).toBe('Failed')
  })

  it('distinguishes AI completion from grievance resolution', () => {
    const open = deriveOfficerAiStatusMeta('COMPLETED', { grievanceStatus: 'IN_PROGRESS' })
    expect(open.label).toBe('AI work complete')
    expect(open.humanActionNeeded).toBe(true)
    expect(open.description.toLowerCase()).toContain('awaiting officer resolution')

    const closed = deriveOfficerAiStatusMeta('COMPLETED', { grievanceStatus: 'CLOSED' })
    expect(closed.humanActionNeeded).toBe(false)
  })
})
