import React, { useEffect, useId, useMemo, useRef, useState } from 'react'
import { CornerDownLeft, Search, SearchX, X } from 'lucide-react'
import { DEFAULT_ICON_STROKE } from './icons/iconSizes'
import { IconButton } from './ui/Button'
import { useFocusTrap } from './ui/useFocusTrap'
import type { WorkspaceNavItem } from './WorkspaceShell'

export interface CommandPaletteItem extends WorkspaceNavItem {
  group?: string
}

export interface WorkspaceCommandPaletteProps {
  open: boolean
  onClose: () => void
  items: CommandPaletteItem[]
  onNavigate?: (item: CommandPaletteItem) => void
  placeholder?: string
  emptyMessage?: string
  dialogLabel?: string
}

/**
 * Frontend-only keyboard command palette searching strictly authorized
 * navigation items already exposed to the current user in the shell.
 */
export const WorkspaceCommandPalette: React.FC<WorkspaceCommandPaletteProps> = ({
  open,
  onClose,
  items,
  onNavigate,
  placeholder = 'Search navigation…',
  emptyMessage = 'No matching destinations found.',
  dialogLabel = 'Navigation command palette',
}) => {
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const inputRef = useRef<HTMLInputElement | null>(null)
  const panelRef = useRef<HTMLDivElement | null>(null)
  const listboxId = useId()

  useFocusTrap({
    open,
    containerRef: panelRef,
    onEscape: onClose,
    initialFocusRef: inputRef,
    returnFocusOnClose: true,
  })

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return items
    return items.filter(
      (item) =>
        item.label.toLowerCase().includes(q) ||
        (item.group?.toLowerCase().includes(q) ?? false) ||
        item.id.toLowerCase().includes(q),
    )
  }, [items, query])

  const clampedIndex = filtered.length > 0 ? Math.min(activeIndex, filtered.length - 1) : -1

  useEffect(() => {
    if (!open) return
    const timer = window.setTimeout(() => {
      setQuery('')
      setActiveIndex(0)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [open])

  if (!open) return null

  const activateItem = (item: CommandPaletteItem) => {
    onClose()
    if (onNavigate) {
      onNavigate(item)
      return
    }
    if (item.onClick) {
      item.onClick()
      return
    }
    if (item.href && typeof window !== 'undefined') {
      const currentFull = `${window.location.pathname}${window.location.search}`
      if (currentFull !== item.href) {
        window.history.pushState({}, '', item.href)
        window.dispatchEvent(new PopStateEvent('popstate'))
      }
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/50 px-4 pt-[12vh]"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label={dialogLabel}
        style={{ boxShadow: 'var(--ls-shadow-dialog)' }}
        className="ls-overlay-enter flex w-full max-w-[560px] flex-col overflow-hidden rounded-[var(--ls-radius-dialog)] border border-[var(--ls-border)] bg-[var(--ls-surface-elevated)] text-[var(--ls-ink)]"
      >
        <div className="flex items-center gap-2.5 border-b border-[var(--ls-divider)] px-3.5 py-2.5">
          <Search
            size={16}
            strokeWidth={DEFAULT_ICON_STROKE}
            aria-hidden="true"
            className="shrink-0 text-[var(--ls-muted)]"
          />
          <input
            ref={inputRef}
            type="text"
            role="combobox"
            aria-expanded="true"
            aria-controls={listboxId}
            aria-autocomplete="list"
            aria-activedescendant={
              clampedIndex >= 0 ? `${listboxId}-opt-${clampedIndex}` : undefined
            }
            aria-label={placeholder}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value)
              setActiveIndex(0)
            }}
            onKeyDown={(e) => {
              if (e.key === 'ArrowDown') {
                e.preventDefault()
                setActiveIndex((prev) =>
                  filtered.length === 0 ? 0 : (prev + 1) % filtered.length,
                )
              } else if (e.key === 'ArrowUp') {
                e.preventDefault()
                setActiveIndex((prev) =>
                  filtered.length === 0 ? 0 : (prev - 1 + filtered.length) % filtered.length,
                )
              } else if (e.key === 'Enter' && clampedIndex >= 0) {
                e.preventDefault()
                const target = filtered[clampedIndex]
                if (target) activateItem(target)
              }
            }}
            placeholder={placeholder}
            className="min-h-8 w-full min-w-0 bg-transparent text-sm text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)] focus:outline-none ls-no-inner-outline"
          />
          <IconButton
            label="Close search"
            size="sm"
            onClick={onClose}
            icon={<X size={15} strokeWidth={DEFAULT_ICON_STROKE} />}
          />
        </div>

        <div
          id={listboxId}
          role="listbox"
          aria-label={dialogLabel}
          className="max-h-80 overflow-y-auto overscroll-contain p-1.5"
        >
          {filtered.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-2 py-10 text-center text-sm text-[var(--ls-muted)]">
              <SearchX size={24} strokeWidth={1.5} aria-hidden="true" />
              <p>{emptyMessage}</p>
            </div>
          ) : (
            filtered.map((item, idx) => {
              const isSelected = idx === clampedIndex
              const prevGroup = idx > 0 ? filtered[idx - 1]?.group : undefined
              const showGroup = item.group && item.group !== prevGroup
              return (
                <React.Fragment key={`${item.group ?? 'nav'}-${item.id}`}>
                  {showGroup && (
                    <div className="px-2.5 pb-1 pt-2 text-[11px] font-medium text-[var(--ls-muted)]">
                      {item.group}
                    </div>
                  )}
                  <button
                    type="button"
                    id={`${listboxId}-opt-${idx}`}
                    role="option"
                    aria-selected={isSelected}
                    onMouseEnter={() => setActiveIndex(idx)}
                    onClick={() => activateItem(item)}
                    className={`flex w-full items-center justify-between gap-3 rounded-[var(--ls-radius-button)] px-2.5 py-2 text-left text-sm ls-transition-color ${
                      isSelected
                        ? 'bg-[var(--ls-selected)] text-[var(--ls-heading)] font-medium'
                        : 'text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]'
                    }`}
                  >
                    <span className="flex min-w-0 items-center gap-2.5">
                      {item.icon ? (
                        <span
                          aria-hidden="true"
                          className={`inline-flex shrink-0 items-center ${
                            isSelected ? 'text-[var(--ls-heading)]' : 'text-[var(--ls-muted)]'
                          }`}
                        >
                          {item.icon}
                        </span>
                      ) : null}
                      <span className="truncate">{item.label}</span>
                    </span>
                    {isSelected && (
                      <CornerDownLeft
                        size={14}
                        strokeWidth={DEFAULT_ICON_STROKE}
                        aria-hidden="true"
                        className="shrink-0 text-[var(--ls-muted)]"
                      />
                    )}
                  </button>
                </React.Fragment>
              )
            })
          )}
        </div>

        <div className="flex items-center justify-between gap-2 border-t border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3.5 py-2 text-[11px] text-[var(--ls-muted)]">
          <div className="flex items-center gap-3">
            <span>↑↓ Navigate</span>
            <span>↵ Open</span>
          </div>
          <span>Esc Close</span>
        </div>
      </div>
    </div>
  )
}
