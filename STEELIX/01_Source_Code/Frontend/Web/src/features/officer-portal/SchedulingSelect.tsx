import React, { useEffect, useId, useRef, useState } from 'react'
import { Check, ChevronDown } from 'lucide-react'
import { DEFAULT_ICON_STROKE } from '../../components/icons/iconSizes'

export interface SchedulingSelectOption {
  value: string
  label: string
  hint?: string
}

export interface SchedulingSelectProps {
  id: string
  labelId?: string
  value: string
  options: SchedulingSelectOption[]
  onChange: (nextValue: string) => void
  placeholder?: string
  disabled?: boolean
}

/**
 * Accessible bounded select dropdown whose menu strictly matches the trigger width
 * and wraps long civic titles or contractor names without overlapping neighboring inputs.
 */
export const SchedulingSelect: React.FC<SchedulingSelectProps> = ({
  id,
  labelId,
  value,
  options,
  onChange,
  placeholder = 'Select option',
  disabled = false,
}) => {
  const [open, setOpen] = useState(false)
  const [highlightedIndex, setHighlightedIndex] = useState(0)
  const rootRef = useRef<HTMLDivElement | null>(null)
  const listboxId = useId()

  const selectedIndex = options.findIndex((o) => o.value === value)
  const selectedOption = selectedIndex >= 0 ? options[selectedIndex] : null

  useEffect(() => {
    if (!open) return
    const handlePointerDown = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false)
      }
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', handlePointerDown)
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('mousedown', handlePointerDown)
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [open])

  const openMenu = () => {
    if (disabled || options.length === 0) return
    setHighlightedIndex(selectedIndex >= 0 ? selectedIndex : 0)
    setOpen(true)
  }

  const commitOption = (opt: SchedulingSelectOption) => {
    onChange(opt.value)
    setOpen(false)
  }

  const handleTriggerKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
    if (disabled) return
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      if (!open) {
        openMenu()
      } else {
        setHighlightedIndex((prev) => Math.min(options.length - 1, prev + 1))
      }
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      if (!open) {
        openMenu()
      } else {
        setHighlightedIndex((prev) => Math.max(0, prev - 1))
      }
    } else if (e.key === 'Enter' || e.key === ' ') {
      if (open && options[highlightedIndex]) {
        e.preventDefault()
        commitOption(options[highlightedIndex])
      }
    }
  }

  return (
    <div ref={rootRef} className="relative mt-1 w-full">
      <button
        id={id}
        type="button"
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={listboxId}
        aria-labelledby={labelId}
        disabled={disabled}
        title={selectedOption?.label ?? placeholder}
        onClick={() => (open ? setOpen(false) : openMenu())}
        onKeyDown={handleTriggerKeyDown}
        className="flex min-h-9 w-full items-center justify-between gap-2 rounded-[var(--ls-radius-input)] border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-left text-xs text-[var(--ls-ink)] ls-transition-color hover:border-[var(--ls-border-interactive)] disabled:cursor-not-allowed disabled:bg-[var(--ls-disabled-bg)] disabled:opacity-60"
      >
        <span className="min-w-0 flex-1 truncate">
          {selectedOption?.label ?? placeholder}
        </span>
        <ChevronDown
          size={15}
          strokeWidth={DEFAULT_ICON_STROKE}
          aria-hidden="true"
          className={`shrink-0 text-[var(--ls-muted)] ls-transition-interactive ${
            open ? 'rotate-180' : ''
          }`}
        />
      </button>

      {open && options.length > 0 ? (
        <ul
          id={listboxId}
          role="listbox"
          aria-labelledby={labelId}
          style={{ boxShadow: 'var(--ls-shadow-popover)' }}
          className="ls-overlay-enter absolute left-0 top-full z-30 mt-1 max-h-60 w-full overflow-y-auto overscroll-contain rounded-[var(--ls-radius-dropdown)] border border-[var(--ls-border)] bg-[var(--ls-surface-elevated)] p-1 text-xs"
        >
          {options.map((opt, idx) => {
            const isSelected = opt.value === value
            const isHighlighted = idx === highlightedIndex
            return (
              <li key={`${opt.value || '__empty__'}-${idx}`} role="presentation">
                <button
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  onMouseEnter={() => setHighlightedIndex(idx)}
                  onClick={() => commitOption(opt)}
                  className={`flex w-full items-start justify-between gap-2 rounded-[var(--ls-radius-xs)] px-2.5 py-2 text-left ls-transition-color ${
                    isSelected
                      ? 'bg-[var(--ls-selected)] font-medium text-[var(--ls-ink)]'
                      : isHighlighted
                        ? 'bg-[var(--ls-hover)] text-[var(--ls-ink)]'
                        : 'text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]'
                  }`}
                >
                  <span className="min-w-0 flex-1 whitespace-normal break-words leading-snug">
                    <span className="block">{opt.label}</span>
                    {opt.hint ? (
                      <span className="mt-0.5 block text-[11px] font-normal text-[var(--ls-muted)]">
                        {opt.hint}
                      </span>
                    ) : null}
                  </span>
                  {isSelected ? (
                    <Check
                      size={14}
                      strokeWidth={DEFAULT_ICON_STROKE}
                      aria-hidden="true"
                      className="mt-0.5 shrink-0 text-[var(--ls-ink)]"
                    />
                  ) : null}
                </button>
              </li>
            )
          })}
        </ul>
      ) : null}
    </div>
  )
}
