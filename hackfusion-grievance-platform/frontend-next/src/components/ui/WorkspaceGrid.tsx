'use client'
import React, { useRef } from 'react'

export type ContainerMeasure = 'fluid' | 'form' | 'reading'

const MEASURE_CLASSES: Record<ContainerMeasure, string> = {
  fluid: 'w-full',
  form: 'w-full max-w-3xl',
  reading: 'w-full max-w-2xl',
}

export interface PageContainerProps {
  measure?: ContainerMeasure
  className?: string
  children: React.ReactNode
}

export const PageContainer: React.FC<PageContainerProps> = ({
  measure = 'fluid',
  className = '',
  children,
}) => (
  <div className={`min-w-0 space-y-5 ${MEASURE_CLASSES[measure]} ${className}`}>{children}</div>
)

export interface SplitWorkspaceProps {
  listPane: React.ReactNode
  detailPane?: React.ReactNode
  inspectorPane?: React.ReactNode
  hideListWhenDetailOnNarrow?: boolean
  resizable?: boolean
  listWidthPx?: number
  onListWidthChange?: (nextWidthPx: number) => void
  minListWidthPx?: number
  maxListWidthPx?: number
  independentScroll?: boolean
  className?: string
}

export const SplitWorkspace: React.FC<SplitWorkspaceProps> = ({
  listPane,
  detailPane,
  inspectorPane,
  hideListWhenDetailOnNarrow = true,
  resizable = false,
  listWidthPx = 380,
  onListWidthChange,
  minListWidthPx = 300,
  maxListWidthPx = 560,
  independentScroll = false,
  className = '',
}) => {
  const hasDetail = Boolean(detailPane)
  const hasInspector = Boolean(inspectorPane)
  const containerRef = useRef<HTMLDivElement | null>(null)
  const clampedWidth = Math.max(minListWidthPx, Math.min(maxListWidthPx, listWidthPx))

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!resizable || !onListWidthChange || !containerRef.current) return
    e.preventDefault()
    const rect = containerRef.current.getBoundingClientRect()
    const onMove = (ev: PointerEvent) => {
      const next = Math.round(ev.clientX - rect.left)
      onListWidthChange(Math.max(minListWidthPx, Math.min(maxListWidthPx, next)))
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (!resizable || !onListWidthChange) return
    if (e.key === 'ArrowLeft') {
      e.preventDefault()
      onListWidthChange(Math.max(minListWidthPx, clampedWidth - 20))
    } else if (e.key === 'ArrowRight') {
      e.preventDefault()
      onListWidthChange(Math.min(maxListWidthPx, clampedWidth + 20))
    }
  }

  const scrollPaneCls = independentScroll
    ? 'min-w-0 lg:h-full lg:min-h-0 lg:overflow-y-auto lg:overscroll-contain'
    : 'min-w-0'

  if (resizable && hasDetail && !hasInspector) {
    return (
      <div
        ref={containerRef}
        className={`flex min-w-0 flex-col lg:h-full lg:min-h-0 lg:flex-row lg:items-stretch ${className}`}
      >
        <section
          className={`${hideListWhenDetailOnNarrow ? 'hidden lg:block' : ''} shrink-0 ${scrollPaneCls} lg:w-[var(--ls-split-left)] lg:pr-2`}
          style={{ ['--ls-split-left' as string]: `${clampedWidth}px` }}
        >
          {listPane}
        </section>

        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize grievance inbox pane"
          aria-valuemin={minListWidthPx}
          aria-valuemax={maxListWidthPx}
          aria-valuenow={clampedWidth}
          tabIndex={0}
          onPointerDown={handlePointerDown}
          onKeyDown={handleKeyDown}
          className="hidden w-2 shrink-0 cursor-col-resize items-center justify-center rounded transition-colors hover:bg-[var(--ls-hover)] focus:bg-[var(--ls-selected)] focus:outline-none lg:flex"
          title="Drag or use arrow keys to resize panes"
        >
          <span className="h-12 w-px bg-[var(--ls-divider)]" aria-hidden="true" />
        </div>

        <section className={`min-w-0 flex-1 ${scrollPaneCls} lg:pl-2`}>{detailPane}</section>
      </div>
    )
  }

  const gridCols = !hasDetail
    ? 'grid-cols-1'
    : hasInspector
      ? 'grid-cols-1 lg:grid-cols-[minmax(320px,400px)_minmax(0,1fr)] xl:grid-cols-[minmax(320px,380px)_minmax(0,1fr)_280px]'
      : 'grid-cols-1 lg:grid-cols-[minmax(320px,420px)_minmax(0,1fr)]'

  return (
    <div className={`grid min-w-0 gap-4 lg:h-full lg:min-h-0 ${gridCols} ${className}`}>
      <section className={`${hasDetail && hideListWhenDetailOnNarrow ? 'hidden lg:block' : ''} ${scrollPaneCls}`}>
        {listPane}
      </section>
      {hasDetail && <section className={scrollPaneCls}>{detailPane}</section>}
      {hasInspector && <aside className="min-w-0">{inspectorPane}</aside>}
    </div>
  )
}
