import { describe, expect, it } from 'vitest'
import {
  getCachedOfficerIsAdmin,
  getCachedOfficerScope,
  invalidateOfficerScopeCache,
  setCachedOfficerScope,
} from './officerScopeCache'

describe('officerScopeCache', () => {
  it('stores and invalidates admin flag synchronously within TTL', () => {
    invalidateOfficerScopeCache()
    expect(getCachedOfficerIsAdmin()).toBe(false)

    setCachedOfficerScope('user-1', {
      actorUserId: 'user-1',
      primaryRole: 'admin',
      isAdmin: true,
      assignments: [],
      permittedDepartments: [],
    })

    expect(getCachedOfficerScope()?.userId).toBe('user-1')
    expect(getCachedOfficerIsAdmin()).toBe(true)

    invalidateOfficerScopeCache()
    expect(getCachedOfficerScope()).toBeNull()
    expect(getCachedOfficerIsAdmin()).toBe(false)
  })
})
