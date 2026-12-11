import React, { useCallback, useEffect, useMemo, useState } from 'react'
import {
  THEME_STORAGE_KEY,
  ThemeContext,
  loadStoredThemePreference,
  resolveEffectiveTheme,
  type PortalSurface,
  type ThemePreference,
} from './themeContextState'

export const ThemeProvider: React.FC<{
  defaultSurface?: PortalSurface
  children: React.ReactNode
}> = ({ defaultSurface = 'staff', children }) => {
  const [preference, setPreferenceState] = useState<ThemePreference>(() =>
    loadStoredThemePreference(),
  )
  const [portalSurface, setPortalSurface] = useState<PortalSurface>(defaultSurface)

  const theme = useMemo(
    () => resolveEffectiveTheme(preference, portalSurface),
    [preference, portalSurface],
  )

  useEffect(() => {
    if (typeof document === 'undefined') return
    document.documentElement.dataset.theme = theme
  }, [theme])

  const setPreference = useCallback((next: ThemePreference) => {
    setPreferenceState(next)
    if (typeof window !== 'undefined') {
      try {
        window.localStorage.setItem(THEME_STORAGE_KEY, next)
      } catch {
        // Ignore restricted storage
      }
    }
  }, [])

  const value = useMemo(
    () => ({
      preference,
      portalSurface,
      theme,
      setPreference,
      setPortalSurface,
    }),
    [preference, portalSurface, theme, setPreference],
  )

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
}
