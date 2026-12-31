import React, { useId } from 'react'
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronDown } from 'lucide-react'
import { cn } from '../../lib/cn'
import { DEFAULT_ICON_STROKE } from '../icons/iconSizes'

export type SortDirection = 'asc' | 'desc' | null

export interface DataTableColumn<Row> {
  id: string
  header: string
  sortable?: boolean
  align?: 'left' | 'right'
  widthClassName?: string
  renderCell: (row: Row) => React.ReactNode
}

export interface DataTableProps<Row> {
  ariaLabel: string
  columns: DataTableColumn<Row>[]
  rows: Row[]
  getRowKey: (row: Row) => string
  onRowActivate?: (row: Row) => void
  selectedRowKey?: string | null
  density?: 'compact' | 'comfortable'
  sortColumnId?: string | null
  sortDirection?: SortDirection
  onSortChange?: (columnId: string) => void
  loading?: boolean
  loadingState?: React.ReactNode
  emptyState?: React.ReactNode
  errorState?: React.ReactNode
}

export function DataTable<Row>({
  ariaLabel,
  columns,
  rows,
  getRowKey,
  onRowActivate,
  selectedRowKey,
  density = 'compact',
  sortColumnId,
  sortDirection = null,
  onSortChange,
  loading = false,
  loadingState,
  emptyState,
  errorState,
}: DataTableProps<Row>) {
  if (errorState) return <>{errorState}</>
  if (loading && loadingState && rows.length === 0) return <>{loadingState}</>
  if (!loading && rows.length === 0 && emptyState) return <>{emptyState}</>

  const rowPadClass = density === 'comfortable' ? 'py-3.5' : 'py-2.5'

  return (
    <div
      role="region"
      aria-label={ariaLabel}
      tabIndex={0}
      className="w-full min-w-0 overflow-x-auto rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--ls-focus-ring)]"
    >
      <table className="w-full border-collapse text-left text-sm">
        <thead className="border-b border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]">
          <tr>
            {columns.map((col) => {
              const isSorted = sortColumnId === col.id && sortDirection !== null
              const ariaSort = col.sortable
                ? isSorted
                  ? sortDirection === 'asc'
                    ? 'ascending'
                    : 'descending'
                  : 'none'
                : undefined

              return (
                <th
                  key={col.id}
                  scope="col"
                  aria-sort={ariaSort}
                  className={cn(
                    'px-4 py-2.5 text-xs font-medium text-[var(--ls-muted)] whitespace-nowrap',
                    col.align === 'right' ? 'text-right' : 'text-left',
                    col.widthClassName,
                  )}
                >
                  {col.sortable && onSortChange ? (
                    <button
                      type="button"
                      onClick={() => onSortChange(col.id)}
                      className={cn(
                        'inline-flex items-center gap-1 rounded-[var(--ls-radius-xs)] px-1.5 py-0.5 text-xs font-medium ls-transition-color hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]',
                        isSorted ? 'text-[var(--ls-ink)]' : 'text-[var(--ls-muted)]',
                      )}
                    >
                      <span>{col.header}</span>
                      {isSorted ? (
                        sortDirection === 'asc' ? (
                          <ArrowUp size={13} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
                        ) : (
                          <ArrowDown size={13} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
                        )
                      ) : (
                        <ArrowUpDown size={13} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0 opacity-65" />
                      )}
                    </button>
                  ) : (
                    col.header
                  )}
                </th>
              )
            })}
          </tr>
        </thead>
        <tbody className="divide-y divide-[var(--ls-divider)]">
          {rows.map((row) => {
            const key = getRowKey(row)
            const isSelected = selectedRowKey !== undefined && selectedRowKey === key
            return (
              <tr
                key={key}
                aria-selected={onRowActivate ? isSelected : undefined}
                tabIndex={onRowActivate ? 0 : undefined}
                onClick={(event) => {
                  if (!onRowActivate) return
                  const target = event.target as HTMLElement | null
                  if (target?.closest('button, a, input, select, textarea, label')) return
                  onRowActivate(row)
                }}
                onKeyDown={(event) => {
                  if (!onRowActivate) return
                  const target = event.target as HTMLElement | null
                  if (target !== event.currentTarget) return
                  if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault()
                    onRowActivate(row)
                  }
                }}
                className={cn(
                  'ls-transition-color',
                  onRowActivate && 'cursor-pointer',
                  isSelected ? 'bg-[var(--ls-selected)]' : 'hover:bg-[var(--ls-hover)]',
                )}
              >
                {columns.map((col) => (
                  <td
                    key={col.id}
                    className={cn(
                      'px-4 align-middle text-[var(--ls-ink)]',
                      rowPadClass,
                      col.align === 'right' ? 'text-right ls-tabular' : 'text-left',
                    )}
                  >
                    {col.renderCell(row)}
                  </td>
                ))}
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

export interface ToolbarProps {
  title?: React.ReactNode
  leading?: React.ReactNode
  actions?: React.ReactNode
  className?: string
}

export const Toolbar: React.FC<ToolbarProps> = ({ title, leading, actions, className = '' }) => (
  <div
    className={cn(
      'flex min-w-0 flex-wrap items-center justify-between gap-3 border-b border-[var(--ls-divider)] bg-[var(--ls-surface)] px-4 py-3 sm:px-5',
      className,
    )}
  >
    <div className="flex min-w-0 flex-wrap items-center gap-3">
      {title ? <div className="min-w-0">{title}</div> : null}
      {leading ? <div className="flex min-w-0 flex-wrap items-center gap-2">{leading}</div> : null}
    </div>
    {actions ? <div className="flex min-w-0 max-w-full flex-wrap items-center gap-2">{actions}</div> : null}
  </div>
)

export interface ContextualOption {
  value: string
  label: string
  icon?: React.ReactNode
  disabled?: boolean
}

export interface ContextualSelectorProps {
  label: string
  options: ContextualOption[]
  value: string
  onChange: (nextValue: string) => void
  mode?: 'select' | 'segmented'
  className?: string
}

export const ContextualSelector: React.FC<ContextualSelectorProps> = ({
  label,
  options,
  value,
  onChange,
  mode = 'select',
  className = '',
}) => {
  const selectId = useId()

  if (mode === 'segmented') {
    return (
      <div
        role="radiogroup"
        aria-label={label}
        className={cn(
          'inline-flex flex-wrap items-center gap-0.5 rounded-[var(--ls-radius-button)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-0.5',
          className,
        )}
      >
        {options.map((opt) => {
          const checked = opt.value === value
          return (
            <button
              key={opt.value}
              type="button"
              role="radio"
              aria-checked={checked}
              disabled={opt.disabled}
              onClick={() => onChange(opt.value)}
              className={cn(
                'inline-flex min-h-8 items-center gap-1.5 rounded-[5px] px-3 py-1 text-xs font-medium ls-transition-color disabled:cursor-not-allowed disabled:opacity-50',
                checked
                  ? 'bg-[var(--ls-surface)] text-[var(--ls-ink)] ring-1 ring-[var(--ls-border)]'
                  : 'text-[var(--ls-muted)] hover:text-[var(--ls-ink)]',
              )}
            >
              {opt.icon ? (
                <span aria-hidden="true" className="inline-flex shrink-0 items-center">
                  {opt.icon}
                </span>
              ) : null}
              <span>{opt.label}</span>
            </button>
          )
        })}
      </div>
    )
  }

  return (
    <div className={cn('relative inline-flex min-w-0 items-center', className)}>
      <label htmlFor={selectId} className="sr-only">
        {label}
      </label>
      <select
        id={selectId}
        aria-label={label}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="min-h-9 appearance-none rounded-[var(--ls-radius-input)] border border-[var(--ls-border)] bg-[var(--ls-surface)] pl-3 pr-8 py-1.5 text-sm font-medium text-[var(--ls-ink)] ls-transition-color hover:border-[var(--ls-border-interactive)]"
      >
        {options.map((opt) => (
          <option key={opt.value} value={opt.value} disabled={opt.disabled}>
            {opt.label}
          </option>
        ))}
      </select>
      <ChevronDown
        size={15}
        strokeWidth={DEFAULT_ICON_STROKE}
        aria-hidden="true"
        className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--ls-muted)]"
      />
    </div>
  )
}
