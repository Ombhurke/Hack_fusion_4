'use client'
import React, { useEffect, useId, useRef, useState } from 'react'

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
        className="flex min-h-[34px] w-full items-center justify-between gap-2 rounded-[var(--ls-radius-control)] border border-slate-300 bg-white px-2.5 py-1.5 text-left text-xs text-slate-900 transition-colors hover:border-slate-400 focus:border-[#24586D] focus:outline-none focus:ring-2 focus:ring-[#24586D]/20 disabled:cursor-not-allowed disabled:opacity-60"
      >
        <span className="min-w-0 flex-1 truncate">
          {selectedOption?.label ?? placeholder}
        </span>
        <svg
          viewBox="0 0 20 20"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.75}
          aria-hidden="true"
          className={`h-4 w-4 shrink-0 text-slate-500 transition-transform duration-150 ${
            open ? 'rotate-180' : ''
          }`}
        >
          <path d="m6 8 4 4 4-4" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>

      {open && options.length > 0 ? (
        <ul
          id={listboxId}
          role="listbox"
          aria-labelledby={labelId}
          className="absolute left-0 top-full z-30 mt-1 max-h-60 w-full overflow-y-auto rounded-md border border-slate-200 bg-white py-1 text-xs shadow-lg"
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
                  className={`flex w-full items-start justify-between gap-2 px-3 py-2 text-left transition-colors ${
                    isSelected
                      ? 'bg-[#24586D]/10 font-medium text-[#1E4B5D]'
                      : isHighlighted
                        ? 'bg-slate-100 text-slate-900'
                        : 'text-slate-800 hover:bg-slate-50'
                  }`}
                >
                  <span className="min-w-0 flex-1 whitespace-normal break-words leading-snug">
                    <span className="block">{opt.label}</span>
                    {opt.hint ? (
                      <span className="mt-0.5 block text-[11px] font-normal text-slate-500">
                        {opt.hint}
                      </span>
                    ) : null}
                  </span>
                  {isSelected ? (
                    <svg
                      viewBox="0 0 20 20"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth={2}
                      aria-hidden="true"
                      className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#24586D]"
                    >
                      <path d="m5 10 3.5 3.5L15 7" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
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
