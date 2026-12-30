import { describe, expect, it } from 'vitest'
import { extractApiErrorDetail } from './apiError'

describe('extractApiErrorDetail', () => {
  it('returns plain string details cleanly', () => {
    expect(extractApiErrorDetail({ detail: 'Forbidden scope' }, 'Fallback')).toBe('Forbidden scope')
  })

  it('formats FastAPI 422 validation arrays without [object Object]', () => {
    const out = extractApiErrorDetail(
      {
        detail: [
          { loc: ['body', 'department_id'], msg: 'Input should be a valid UUID' },
          { loc: ['body', 'reason'], msg: 'String should have at least 3 characters' },
        ],
      },
      'Fallback',
    )
    expect(out).toBe(
      'department_id: Input should be a valid UUID; reason: String should have at least 3 characters',
    )
    expect(out).not.toContain('[object Object]')
  })

  it('extracts message from structured detail objects', () => {
    expect(
      extractApiErrorDetail({ detail: { message: 'Draft validation failed' } }, 'Fallback'),
    ).toBe('Draft validation failed')
  })

  it('falls back cleanly for unknown object shapes', () => {
    expect(extractApiErrorDetail({ detail: { unexpected: 123 } }, 'Request failed')).toBe(
      'Request failed',
    )
    expect(extractApiErrorDetail(null, 'Request failed')).toBe('Request failed')
  })
})
