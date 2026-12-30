import React from 'react'
import type { QueueNextStepKey } from './officerQueueHelpers'

export const IconList: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.7} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <path d="M7 5h10M7 10h10M7 15h10M3.5 5h.01M3.5 10h.01M3.5 15h.01" />
  </svg>
)

export const IconCalendar: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.65} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <rect x="3" y="4.5" width="14" height="12.5" rx="2" />
    <path d="M3 8.5h14M6.5 2.5v3M13.5 2.5v3" />
  </svg>
)

export const IconSearch: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.75} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <circle cx="9" cy="9" r="5.5" />
    <path d="m16.5 16.5-3.4-3.4" />
  </svg>
)

export const IconSliders: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.65} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <path d="M3 5.5h8m3 0h3M11 3.5v4M3 10h2m3 0h9M5 8v4M3 14.5h9m3 0h2M12 12.5v4" />
  </svg>
)

export const IconMonitor: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.65} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <rect x="2.5" y="3.5" width="15" height="10" rx="1.8" />
    <path d="M7 16.5h6M10 13.5v3" />
  </svg>
)

export const IconUserPlus: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.65} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <circle cx="8" cy="6.5" r="3" />
    <path d="M2.5 16c0-2.6 2.5-4.5 5.5-4.5s5.5 1.9 5.5 4.5M15.5 7v5M13 9.5h5" />
  </svg>
)

export const IconChevronRight: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <path d="m7.5 5 5 5-5 5" />
  </svg>
)

export const IconChevronLeft: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <path d="m12.5 5-5 5 5 5" />
  </svg>
)

export const IconMapPin: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.65} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <path d="M10 17s5.5-4.5 5.5-8.5a5.5 5.5 0 1 0-11 0C4.5 12.5 10 17 10 17Z" />
    <circle cx="10" cy="8.5" r="1.8" />
  </svg>
)

export const IconUser: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.65} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <circle cx="10" cy="6.5" r="3" />
    <path d="M4 16.5c0-2.8 2.7-4.8 6-4.8s6 2 6 4.8" />
  </svg>
)

export const IconClock: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.65} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <circle cx="10" cy="10" r="7" />
    <path d="M10 6v4l2.5 1.8" />
  </svg>
)

export const IconSparkles: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.65} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <path d="M10 3.2 11.4 7l3.8 1.4-3.8 1.4L10 13.6 8.6 9.8 4.8 8.4 8.6 7 10 3.2Z" />
    <path d="m15.2 12.5.6 1.7 1.7.6-1.7.6-.6 1.7-.6-1.7-1.7-.6 1.7-.6.6-1.7Z" />
  </svg>
)

export const IconClipboardCheck: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.65} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <rect x="4" y="4" width="12" height="13" rx="2" />
    <path d="M7.5 4V3a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1v1" />
    <path d="m7.5 10.5 1.7 1.7 3.3-3.4" />
  </svg>
)

export const IconMail: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.65} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <rect x="2.5" y="4.5" width="15" height="11" rx="2" />
    <path d="m3.5 6 6.5 4.8L16.5 6" />
  </svg>
)

export const IconMessageSquare: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.65} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <path d="M4 4.5h12a1.5 1.5 0 0 1 1.5 1.5v7A1.5 1.5 0 0 1 16 14.5H8l-4 3v-3H4A1.5 1.5 0 0 1 2.5 13V6A1.5 1.5 0 0 1 4 4.5Z" />
  </svg>
)

export const IconCheck: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <path d="m4.5 10.5 3.5 3.5 7.5-7.8" />
  </svg>
)

export const IconAlert: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.7} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
    <circle cx="10" cy="10" r="7" />
    <path d="M10 6.5v4.2M10 13.5h.01" />
  </svg>
)

export const IconDots: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 20 20" fill="currentColor" className={className} aria-hidden="true">
    <circle cx="4.5" cy="10" r="1.4" />
    <circle cx="10" cy="10" r="1.4" />
    <circle cx="15.5" cy="10" r="1.4" />
  </svg>
)

export const NextStepBadge: React.FC<{ stepKey: QueueNextStepKey }> = ({ stepKey }) => {
  switch (stepKey) {
    case 'ai_working':
      return (
        <span className="inline-flex shrink-0 items-center gap-1.5 text-sm font-semibold text-[var(--ls-state-info-fg)]">
          <IconSparkles className="h-4 w-4 shrink-0" />
          <span>AI working</span>
        </span>
      )
    case 'external_reply':
      return (
        <span
          className="inline-flex shrink-0 items-center gap-1.5 text-sm font-semibold"
          style={{ color: 'var(--ls-external-reply-fg, #5b21b6)' }}
        >
          <IconMail className="h-4 w-4 shrink-0" />
          <span>External reply</span>
        </span>
      )
    case 'citizen_feedback':
      return (
        <span
          className="inline-flex shrink-0 items-center gap-1.5 text-sm font-semibold"
          style={{ color: 'var(--ls-brand)' }}
        >
          <IconMessageSquare className="h-4 w-4 shrink-0" />
          <span>Citizen feedback</span>
        </span>
      )
    case 'needs_attention':
      return (
        <span className="inline-flex shrink-0 items-center gap-1.5 text-sm font-semibold text-[var(--ls-state-danger-fg)]">
          <IconAlert className="h-4 w-4 shrink-0" />
          <span>Needs attention</span>
        </span>
      )
    case 'resolved':
      return (
        <span className="inline-flex shrink-0 items-center gap-1.5 text-sm font-semibold text-[var(--ls-state-success-fg)]">
          <IconCheck className="h-4 w-4 shrink-0" />
          <span>Resolved</span>
        </span>
      )
    case 'officer_review':
    default:
      return (
        <span className="inline-flex shrink-0 items-center gap-1.5 text-sm font-semibold text-[var(--ls-state-warning-fg)]">
          <IconClipboardCheck className="h-4 w-4 shrink-0" />
          <span>Officer review</span>
        </span>
      )
  }
}
