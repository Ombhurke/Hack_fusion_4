import React from 'react'
import { cn } from '../../lib/cn'
import { SpinnerIcon } from '../Icons'

export type ButtonVariant = 'primary' | 'secondary' | 'outline' | 'ghost' | 'danger'
export type ButtonSize = 'sm' | 'md' | 'lg'

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant
  size?: ButtonSize
  loading?: boolean
  loadingText?: string
  fullWidth?: boolean
  leadingIcon?: React.ReactNode
  trailingIcon?: React.ReactNode
}

const VARIANT_CLASSES: Record<ButtonVariant, string> = {
  primary:
    'border border-transparent bg-[var(--ls-brand)] text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] active:bg-[var(--ls-brand-active)]',
  secondary:
    'border border-[var(--ls-secondary-border)] bg-[var(--ls-secondary-bg)] text-[var(--ls-secondary-fg)] hover:bg-[var(--ls-secondary-hover)] hover:border-[var(--ls-border-strong)] active:bg-[var(--ls-active)]',
  outline:
    'border border-[var(--ls-border-strong)] bg-transparent text-[var(--ls-ink)] hover:bg-[var(--ls-hover)] hover:border-[var(--ls-border-interactive)] active:bg-[var(--ls-active)]',
  ghost:
    'border border-transparent bg-transparent text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)] active:bg-[var(--ls-active)]',
  danger:
    'border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-fg)] text-white dark:text-[var(--ls-neutral-950)] hover:opacity-90 active:opacity-85',
}

const SIZE_CLASSES: Record<ButtonSize, string> = {
  sm: 'min-h-8 gap-1.5 px-3 py-1.5 text-[13px] leading-4 font-medium rounded-[var(--ls-radius-button)]',
  md: 'min-h-9 gap-2 px-3.5 py-2 text-sm leading-5 font-medium rounded-[var(--ls-radius-button)]',
  lg: 'min-h-11 gap-2 px-5 py-2.5 text-sm leading-5 font-medium rounded-[var(--ls-radius-button)]',
}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  (
    {
      variant = 'secondary',
      size = 'md',
      loading = false,
      loadingText,
      fullWidth = false,
      leadingIcon,
      trailingIcon,
      disabled,
      type = 'button',
      className = '',
      children,
      ...props
    },
    ref,
  ) => {
    const isDisabled = Boolean(disabled || loading)
    return (
      <button
        ref={ref}
        type={type}
        disabled={isDisabled}
        aria-busy={loading || undefined}
        className={cn(
          'inline-flex items-center justify-center whitespace-nowrap select-none ls-transition-color disabled:cursor-not-allowed disabled:opacity-50',
          VARIANT_CLASSES[variant],
          SIZE_CLASSES[size],
          fullWidth && 'w-full',
          className,
        )}
        {...props}
      >
        {loading ? (
          <SpinnerIcon className={size === 'sm' ? 'h-3.5 w-3.5' : 'h-4 w-4'} />
        ) : leadingIcon ? (
          <span className="inline-flex shrink-0 items-center" aria-hidden="true">
            {leadingIcon}
          </span>
        ) : null}
        <span>{loading && loadingText ? loadingText : children}</span>
        {!loading && trailingIcon ? (
          <span className="inline-flex shrink-0 items-center" aria-hidden="true">
            {trailingIcon}
          </span>
        ) : null}
      </button>
    )
  },
)

Button.displayName = 'Button'

export interface IconButtonProps
  extends Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, 'children'> {
  label: string
  tooltip?: string
  icon: React.ReactNode
  variant?: ButtonVariant
  size?: ButtonSize
  loading?: boolean
}

const ICON_SIZE_CLASSES: Record<ButtonSize, string> = {
  sm: 'h-8 w-8 rounded-[var(--ls-radius-button)]',
  md: 'h-9 w-9 rounded-[var(--ls-radius-button)]',
  lg: 'h-11 w-11 rounded-[var(--ls-radius-button)]',
}

export const IconButton = React.forwardRef<HTMLButtonElement, IconButtonProps>(
  (
    {
      label,
      tooltip,
      icon,
      variant = 'ghost',
      size = 'md',
      loading = false,
      disabled,
      type = 'button',
      className = '',
      ...props
    },
    ref,
  ) => {
    const isDisabled = Boolean(disabled || loading)
    return (
      <button
        ref={ref}
        type={type}
        disabled={isDisabled}
        aria-label={label}
        title={tooltip ?? label}
        aria-busy={loading || undefined}
        className={cn(
          'inline-flex shrink-0 items-center justify-center select-none ls-transition-color disabled:cursor-not-allowed disabled:opacity-50',
          VARIANT_CLASSES[variant],
          ICON_SIZE_CLASSES[size],
          className,
        )}
        {...props}
      >
        {loading ? (
          <SpinnerIcon className={size === 'sm' ? 'h-3.5 w-3.5' : 'h-4 w-4'} />
        ) : (
          <span className="inline-flex shrink-0 items-center" aria-hidden="true">
            {icon}
          </span>
        )}
      </button>
    )
  },
)

IconButton.displayName = 'IconButton'
