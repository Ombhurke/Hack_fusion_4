import React, { useId } from 'react'
import { ChevronDown, CircleAlert } from 'lucide-react'
import { cn } from '../../lib/cn'
import { DEFAULT_ICON_STROKE } from '../icons/iconSizes'

export type ControlScale = 'staff' | 'citizen'

const CONTROL_BASE =
  'block w-full min-w-0 rounded-[var(--ls-radius-input)] border bg-[var(--ls-surface)] text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)] ls-transition-color disabled:cursor-not-allowed disabled:bg-[var(--ls-disabled-bg)] disabled:text-[var(--ls-disabled-fg)] disabled:opacity-80'

const CONTROL_SCALE_CLASSES: Record<ControlScale, string> = {
  staff: 'min-h-9 px-3 py-1.5 text-sm leading-5',
  citizen: 'min-h-11 px-3.5 py-2.5 text-base leading-6',
}

function getBorderStateClass(invalid?: boolean): string {
  return invalid
    ? 'border-[var(--ls-state-danger-fg)]'
    : 'border-[var(--ls-border)] hover:border-[var(--ls-border-interactive)] focus-visible:border-[var(--ls-border-interactive)]'
}

export interface InputProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'size'> {
  scale?: ControlScale
  invalid?: boolean
  leadingIcon?: React.ReactNode
  trailingIcon?: React.ReactNode
}

export const Input = React.forwardRef<HTMLInputElement, InputProps>(
  ({ scale = 'staff', invalid, leadingIcon, trailingIcon, className = '', ...props }, ref) => {
    if (leadingIcon || trailingIcon) {
      return (
        <div className="relative flex w-full min-w-0 items-center">
          {leadingIcon && (
            <span
              aria-hidden="true"
              className="pointer-events-none absolute left-3 inline-flex shrink-0 items-center text-[var(--ls-muted)]"
            >
              {leadingIcon}
            </span>
          )}
          <input
            ref={ref}
            aria-invalid={invalid || undefined}
            className={cn(
              CONTROL_BASE,
              CONTROL_SCALE_CLASSES[scale],
              getBorderStateClass(invalid),
              leadingIcon && 'pl-9',
              trailingIcon && 'pr-9',
              className,
            )}
            {...props}
          />
          {trailingIcon && (
            <span className="absolute right-2.5 inline-flex shrink-0 items-center text-[var(--ls-muted)]">
              {trailingIcon}
            </span>
          )}
        </div>
      )
    }

    return (
      <input
        ref={ref}
        aria-invalid={invalid || undefined}
        className={cn(CONTROL_BASE, CONTROL_SCALE_CLASSES[scale], getBorderStateClass(invalid), className)}
        {...props}
      />
    )
  },
)

Input.displayName = 'Input'

export interface TextareaProps extends React.TextareaHTMLAttributes<HTMLTextAreaElement> {
  scale?: ControlScale
  invalid?: boolean
}

export const Textarea = React.forwardRef<HTMLTextAreaElement, TextareaProps>(
  ({ scale = 'staff', invalid, className = '', rows = 3, ...props }, ref) => (
    <textarea
      ref={ref}
      rows={rows}
      aria-invalid={invalid || undefined}
      className={cn(
        CONTROL_BASE,
        scale === 'citizen' ? 'px-3.5 py-2.5 text-base leading-6' : 'px-3 py-2 text-sm leading-5',
        getBorderStateClass(invalid),
        className,
      )}
      {...props}
    />
  ),
)

Textarea.displayName = 'Textarea'

export interface SelectProps extends Omit<React.SelectHTMLAttributes<HTMLSelectElement>, 'size'> {
  scale?: ControlScale
  invalid?: boolean
}

export const Select = React.forwardRef<HTMLSelectElement, SelectProps>(
  ({ scale = 'staff', invalid, className = '', children, ...props }, ref) => (
    <div className="relative w-full min-w-0">
      <select
        ref={ref}
        aria-invalid={invalid || undefined}
        className={cn(
          CONTROL_BASE,
          CONTROL_SCALE_CLASSES[scale],
          'appearance-none pr-9',
          getBorderStateClass(invalid),
          className,
        )}
        {...props}
      >
        {children}
      </select>
      <ChevronDown
        size={16}
        strokeWidth={DEFAULT_ICON_STROKE}
        aria-hidden="true"
        className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--ls-muted)]"
      />
    </div>
  ),
)

Select.displayName = 'Select'

export interface FormFieldProps {
  label: string
  htmlFor?: string
  required?: boolean
  optionalText?: string
  hint?: string
  error?: string | null
  children: (controlProps: {
    id: string
    'aria-describedby'?: string
    'aria-invalid'?: true
  }) => React.ReactNode
  className?: string
}

export const FormField: React.FC<FormFieldProps> = ({
  label,
  htmlFor,
  required = false,
  optionalText,
  hint,
  error,
  children,
  className = '',
}) => {
  const autoId = useId()
  const controlId = htmlFor ?? autoId
  const hintId = hint ? `${controlId}-hint` : undefined
  const errorId = error ? `${controlId}-error` : undefined
  const describedBy = [hintId, errorId].filter(Boolean).join(' ') || undefined

  return (
    <div className={cn('min-w-0 space-y-1.5', className)}>
      <label
        htmlFor={controlId}
        className="flex flex-wrap items-baseline gap-1.5 text-sm font-medium text-[var(--ls-ink)]"
      >
        <span>{label}</span>
        {required ? (
          <span aria-hidden="true" className="text-[var(--ls-state-danger-fg)]">
            *
          </span>
        ) : optionalText ? (
          <span className="text-xs font-normal text-[var(--ls-muted)]">{optionalText}</span>
        ) : null}
      </label>

      {children({
        id: controlId,
        'aria-describedby': describedBy,
        'aria-invalid': error ? true : undefined,
      })}

      {hint && (
        <p id={hintId} className="text-xs leading-relaxed text-[var(--ls-muted)]">
          {hint}
        </p>
      )}
      {error && (
        <p
          id={errorId}
          role="alert"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--ls-state-danger-fg)]"
        >
          <CircleAlert size={14} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
          <span>{error}</span>
        </p>
      )}
    </div>
  )
}
