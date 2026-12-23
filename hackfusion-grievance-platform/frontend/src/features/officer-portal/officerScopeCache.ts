import { subscribeCitizenAuthState } from '../../services/authService'
import type { StaffScopeValue } from '../../services/staffScopeContext'

interface CachedOfficerScope {
  userId: string
  scope: StaffScopeValue
  verifiedAt: number
}

export const OFFICER_SCOPE_TTL_MS = 5 * 60 * 1000
let cachedOfficerScope: CachedOfficerScope | null = null

export function getCachedOfficerScope(): CachedOfficerScope | null {
  if (!cachedOfficerScope) return null
  if (Date.now() - cachedOfficerScope.verifiedAt >= OFFICER_SCOPE_TTL_MS) {
    cachedOfficerScope = null
    return null
  }
  return cachedOfficerScope
}

export function setCachedOfficerScope(userId: string, scope: StaffScopeValue): void {
  cachedOfficerScope = {
    userId,
    scope,
    verifiedAt: Date.now(),
  }
}

export function invalidateOfficerScopeCache(): void {
  cachedOfficerScope = null
}

export function getCachedOfficerIsSupervisor(): boolean {
  return getCachedOfficerScope()?.scope.isSupervisor ?? false
}

subscribeCitizenAuthState((nextSession) => {
  if (!nextSession?.isAuthenticated) {
    invalidateOfficerScopeCache()
    return
  }
  if (
    cachedOfficerScope &&
    nextSession.userId &&
    cachedOfficerScope.userId !== nextSession.userId
  ) {
    invalidateOfficerScopeCache()
  }
})
