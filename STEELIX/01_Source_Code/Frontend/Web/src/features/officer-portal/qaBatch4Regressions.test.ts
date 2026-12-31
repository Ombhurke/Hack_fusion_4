import { describe, expect, it } from 'vitest'
import { classifyB6Visibility } from './b6OperationalEvents'

describe('QA Batch 4 — F8-05 fail-closed B6 visibility classification', () => {
  it('marks staff_restricted and unknown event types as restricted', () => {
    expect(
      classifyB6Visibility('department_employee.work_failed', { visibility: 'staff_restricted' }),
    ).toBe('restricted')
    expect(classifyB6Visibility('ai_approval.rejected', {})).toBe('restricted')
    expect(classifyB6Visibility('incident_link.approve', {})).toBe('restricted')
    expect(classifyB6Visibility('custom.unclassified_event', {})).toBe('restricted')
  })

  it('allows explicitly public non-sensitive events', () => {
    expect(
      classifyB6Visibility('grievance.status_changed', {
        visibility: 'public',
        is_sensitive: false,
        identity_hiding: false,
      }),
    ).toBe('public')
  })

  it('always restricts sensitive or identity_hiding events even when marked public', () => {
    expect(
      classifyB6Visibility('grievance.status_changed', {
        visibility: 'public',
        is_sensitive: true,
      }),
    ).toBe('restricted')
    expect(
      classifyB6Visibility('grievance.status_changed', {
        visibility: 'public',
        identity_hiding: true,
      }),
    ).toBe('restricted')
  })
})
