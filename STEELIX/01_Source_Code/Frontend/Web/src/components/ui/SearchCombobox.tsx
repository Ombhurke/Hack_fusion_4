import React, { useEffect, useId, useRef, useState } from 'react'
import { Check, ChevronDown, Search, SearchX, X } from 'lucide-react'
import { cn } from '../../lib/cn'
import { SpinnerIcon } from '../Icons'
import { DEFAULT_ICON_STROKE } from '../icons/iconSizes'
import { IconButton } from './Button'

export interface SearchInputProps {
  value: string
  onChange: (nextValue: string) => void
  onDebouncedChange?: (debouncedValue: string) => void
  debounceMs?: number
  placeholder?: string
  ariaLabel: string
  clearLabel?: string
  disabled?: boolean
  loading?: boolean
  className?: string
}

export const SearchInput: React.FC<SearchInputProps> = ({
  value,
  onChange,
  onDebouncedChange,
  debounceMs = 250,
  placeholder = 'Search…',
  ariaLabel,
  clearLabel = 'Clear search',
  disabled = false,
  loading = false,
  className = '',
}) => {
  useEffect(() => {
    if (!onDebouncedChange) return
    const timer = window.setTimeout(() => {
      onDebouncedChange(value)
    }, debounceMs)
    return () => window.clearTimeout(timer)
  }, [value, debounceMs, onDebouncedChange])

  return (
    <div className={cn('relative flex min-w-0 items-center', className)}>
      <span
        aria-hidden="true"
        className="pointer-events-none absolute left-3 inline-flex text-[var(--ls-muted)]"
      >
        {loading ? (
          <SpinnerIcon className="h-4 w-4" />
        ) : (
          <Search size={16} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
        )}
      </span>
      <input
        type="search"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        aria-label={ariaLabel}
        disabled={disabled}
        className={cn(
          'min-h-9 w-full min-w-0 rounded-[var(--ls-radius-input)] border border-[var(--ls-border)] bg-[var(--ls-surface)] py-1.5 pl-9 text-sm text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)] ls-transition-color hover:border-[var(--ls-border-interactive)] focus-visible:border-[var(--ls-border-interactive)] disabled:cursor-not-allowed disabled:bg-[var(--ls-disabled-bg)] disabled:opacity-70',
          value && !disabled ? 'pr-9' : 'pr-3',
        )}
      />
      {value && !disabled && (
        <span className="absolute right-0.5">
          <IconButton
            label={clearLabel}
            icon={<X size={14} strokeWidth={DEFAULT_ICON_STROKE} />}
            size="sm"
            onClick={() => {
              onChange('')
              onDebouncedChange?.('')
            }}
          />
        </span>
      )}
    </div>
  )
}

export interface SearchableOption {
  value: string
  label: string
  hint?: string
  disabled?: boolean
}

export interface SearchableSelectProps {
  label: string
  options: SearchableOption[]
  selectedValue: string | null
  onSelect: (option: SearchableOption) => void
  onQueryChange?: (query: string) => void
  placeholder?: string
  loading?: boolean
  error?: string | null
  emptyMessage?: string
  loadingMessage?: string
  clearSelectionLabel?: string
  onClearSelection?: () => void
  disabled?: boolean
}

export const SearchableSelect: React.FC<SearchableSelectProps> = ({
  label,
  options,
  selectedValue,
  onSelect,
  onQueryChange,
  placeholder = 'Search options…',
  loading = false,
  error = null,
  emptyMessage = 'No matching results found.',
  loadingMessage = 'Searching…',
  clearSelectionLabel = 'Clear selection',
  onClearSelection,
  disabled = false,
}) => {
  const uid = useId()
  const inputId = `${uid}-combo`
  const listboxId = `${uid}-listbox`
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const rootRef = useRef<HTMLDivElement | null>(null)

  const selectedOption = options.find((opt) => opt.value === selectedValue) ?? null
  const normalizedQuery = query.trim().toLowerCase()
  const filteredOptions = onQueryChange
    ? options
    : options.filter((opt) => {
        if (!normalizedQuery) return true
        return (
          opt.label.toLowerCase().includes(normalizedQuery) ||
          (opt.hint?.toLowerCase().includes(normalizedQuery) ?? false)
        )
      })

  useEffect(() => {
    if (!open) return
    const handleOutside = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', handleOutside)
    return () => document.removeEventListener('mousedown', handleOutside)
  }, [open])

  const selectOption = (option: SearchableOption) => {
    if (option.disabled) return
    onSelect(option)
    setQuery(option.label)
    setOpen(false)
  }

  const clampedIndex =
    filteredOptions.length > 0 ? Math.min(activeIndex, filteredOptions.length - 1) : -1
  const activeOptionId =
    open && clampedIndex >= 0 ? `${listboxId}-opt-${clampedIndex}` : undefined

  return (
    <div ref={rootRef} className="relative min-w-0 space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <label htmlFor={inputId} className="text-sm font-medium text-[var(--ls-ink)]">
          {label}
        </label>
        {selectedOption && onClearSelection && (
          <button
            type="button"
            onClick={() => {
              onClearSelection()
              setQuery('')
            }}
            className="inline-flex items-center gap-1 rounded text-xs font-medium text-[var(--ls-ink-secondary)] hover:text-[var(--ls-ink)] hover:underline"
          >
            <X size={12} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" />
            <span>{clearSelectionLabel}</span>
          </button>
        )}
      </div>

      <div className="relative">
        <input
          id={inputId}
          type="text"
          role="combobox"
          aria-expanded={open}
          aria-controls={listboxId}
          aria-autocomplete="list"
          aria-activedescendant={activeOptionId}
          disabled={disabled}
          value={open ? query : query || selectedOption?.label || ''}
          placeholder={placeholder}
          onFocus={() => setOpen(true)}
          onChange={(e) => {
            const next = e.target.value
            setQuery(next)
            setActiveIndex(0)
            setOpen(true)
            onQueryChange?.(next)
          }}
          onKeyDown={(e) => {
            if (e.key === 'ArrowDown') {
              e.preventDefault()
              setOpen(true)
              setActiveIndex((prev) =>
                filteredOptions.length === 0 ? 0 : (prev + 1) % filteredOptions.length,
              )
            } else if (e.key === 'ArrowUp') {
              e.preventDefault()
              setOpen(true)
              setActiveIndex((prev) =>
                filteredOptions.length === 0
                  ? 0
                  : (prev - 1 + filteredOptions.length) % filteredOptions.length,
              )
            } else if (e.key === 'Enter' && open && clampedIndex >= 0) {
              e.preventDefault()
              const target = filteredOptions[clampedIndex]
              if (target) selectOption(target)
            } else if (e.key === 'Escape') {
              setOpen(false)
            }
          }}
          className="min-h-9 w-full min-w-0 rounded-[var(--ls-radius-input)] border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 pr-9 text-sm text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)] ls-transition-color hover:border-[var(--ls-border-interactive)] disabled:cursor-not-allowed disabled:bg-[var(--ls-disabled-bg)] disabled:opacity-70"
        />
        <span
          aria-hidden="true"
          className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--ls-muted)]"
        >
          {loading ? (
            <SpinnerIcon className="h-4 w-4" />
          ) : (
            <ChevronDown size={16} strokeWidth={DEFAULT_ICON_STROKE} />
          )}
        </span>
      </div>

      {open && (
        <div
          id={listboxId}
          role="listbox"
          aria-label={label}
          style={{ boxShadow: 'var(--ls-shadow-popover)' }}
          className="absolute z-40 max-h-60 w-full overflow-y-auto overscroll-contain rounded-[var(--ls-radius-dropdown)] border border-[var(--ls-divider)] bg-[var(--ls-surface-elevated)] py-1"
        >
          {error ? (
            <p role="alert" className="px-3 py-2 text-xs text-[var(--ls-state-danger-fg)]">
              {error}
            </p>
          ) : loading && filteredOptions.length === 0 ? (
            <p className="flex items-center gap-2 px-3 py-2.5 text-xs text-[var(--ls-muted)]">
              <SpinnerIcon className="h-3.5 w-3.5" />
              <span>{loadingMessage}</span>
            </p>
          ) : filteredOptions.length === 0 ? (
            <p className="flex items-center gap-2 px-3 py-2.5 text-xs text-[var(--ls-muted)]">
              <SearchX size={14} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" />
              <span>{emptyMessage}</span>
            </p>
          ) : (
            filteredOptions.map((option, index) => {
              const isSelected = option.value === selectedValue
              const isActive = index === clampedIndex
              return (
                <div
                  key={option.value}
                  id={`${listboxId}-opt-${index}`}
                  role="option"
                  aria-selected={isSelected}
                  aria-disabled={option.disabled || undefined}
                  onMouseDown={(e) => {
                    e.preventDefault()
                    selectOption(option)
                  }}
                  className={cn(
                    'flex cursor-pointer items-center justify-between gap-2 px-3 py-2 text-sm ls-transition-color',
                    option.disabled
                      ? 'cursor-not-allowed opacity-50'
                      : isSelected
                        ? 'bg-[var(--ls-selected)] font-medium text-[var(--ls-ink)]'
                        : isActive
                          ? 'bg-[var(--ls-hover)] text-[var(--ls-ink)]'
                          : 'text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]',
                  )}
                >
                  <div className="flex min-w-0 flex-col">
                    <span className="truncate">{option.label}</span>
                    {option.hint && (
                      <span className="truncate text-xs text-[var(--ls-muted)]">{option.hint}</span>
                    )}
                  </div>
                  {isSelected && (
                    <Check
                      size={15}
                      strokeWidth={DEFAULT_ICON_STROKE}
                      aria-hidden="true"
                      className="shrink-0 text-[var(--ls-ink)]"
                    />
                  )}
                </div>
              )
            })
          )}
        </div>
      )}
    </div>
  )
}
