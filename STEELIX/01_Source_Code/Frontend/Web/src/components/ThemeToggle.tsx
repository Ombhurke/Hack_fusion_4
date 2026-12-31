import React from 'react'
import { Moon, Sun } from 'lucide-react'
import { useTheme } from '../theme/themeContextState'
import { DEFAULT_ICON_STROKE } from './icons/iconSizes'
import { IconButton } from './ui/Button'

export interface ThemeToggleProps {
  variant?: 'icon' | 'menu-item'
  className?: string
  onToggle?: () => void
}

/**
 * Presentation-only toggle between the active portal light theme (`staff` / `citizen`)
 * and the dark `graphite` appearance via ThemeProvider (`loksuno.theme_preference`).
 */
export const ThemeToggle: React.FC<ThemeToggleProps> = ({
  variant = 'icon',
  className = '',
  onToggle,
}) => {
  const { theme, setPreference } = useTheme()
  const isDark = theme === 'graphite'
  const label = isDark ? 'Switch to light theme' : 'Switch to dark theme'

  const handleToggle = () => {
    setPreference(isDark ? 'auto' : 'graphite')
    onToggle?.()
  }

  if (variant === 'menu-item') {
    return (
      <button
        type="button"
        role="menuitem"
        onClick={handleToggle}
        className={`flex w-full items-center gap-2.5 rounded-[var(--ls-radius-xs)] px-2.5 py-2 text-left text-sm text-[var(--ls-ink)] ls-transition-color hover:bg-[var(--ls-hover)] ${className}`}
      >
        {isDark ? (
          <Sun size={16} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0 text-[var(--ls-muted)]" />
        ) : (
          <Moon size={16} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0 text-[var(--ls-muted)]" />
        )}
        <span>{isDark ? 'Light theme' : 'Dark theme'}</span>
      </button>
    )
  }

  return (
    <IconButton
      label={label}
      tooltip={label}
      variant="outline"
      size="sm"
      onClick={handleToggle}
      className={`border-[var(--ls-border)] bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] hover:text-[var(--ls-ink)] ${className}`}
      icon={
        isDark ? (
          <Sun size={15} strokeWidth={DEFAULT_ICON_STROKE} />
        ) : (
          <Moon size={15} strokeWidth={DEFAULT_ICON_STROKE} />
        )
      }
    />
  )
}
