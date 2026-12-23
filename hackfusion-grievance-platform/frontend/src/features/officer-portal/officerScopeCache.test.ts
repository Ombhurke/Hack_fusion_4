import { describe, expect, it } from 'vitest'
import {
  getCachedOfficerIsSupervisor,
  getCachedOfficerScope,
  invalidateOfficerScopeCache,
  setCachedOfficerScope,
} from './officerScopeCache'

describe('officerScopeCache isolation and invalidation', () => {
  it('stores, returns, and invalidates user-scoped supervisor status cleanly', () => {
    invalidateOfficerScopeCache()
    expect(getCachedOfficerIsSupervisor()).toBe(false)

    setCachedOfficerScope('user-sup-1', {
      actorUserId: 'user-sup-1',
      primaryRole: 'supervisor',
      isSupervisor: true,
      isAdmin: false,
      assignments: [],
      permittedDepartments: [],
    })
    expect(getCachedOfficerScope()?.userId).toBe('user-sup-1')
    expect(getCachedOfficerIsSupervisor()).toBe(true)

    invalidateOfficerScopeCache()
    expect(getCachedOfficerScope()).toBeNull()
    expect(getCachedOfficerIsSupervisor()).toBe(false)
  })
})
