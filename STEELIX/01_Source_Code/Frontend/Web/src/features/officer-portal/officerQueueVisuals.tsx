import React from 'react'
import {
  CalendarDays,
  Check,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  ClipboardCheck,
  Clock3,
  Ellipsis,
  List,
  Mail,
  MapPin,
  MessageSquare,
  Monitor,
  Search,
  SlidersHorizontal,
  Sparkles,
  UserPlus,
  UserRound,
  type LucideIcon,
} from 'lucide-react'
import { DEFAULT_ICON_STROKE } from '../../components/icons/iconSizes'
import type { QueueNextStepKey } from './officerQueueHelpers'

const wrap = (Icon: LucideIcon) => {
  const Component: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
    <Icon strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" focusable={false} className={`shrink-0 ${className}`} />
  )
  return Component
}

export const IconList = wrap(List)
export const IconCalendar = wrap(CalendarDays)
export const IconSearch = wrap(Search)
export const IconSliders = wrap(SlidersHorizontal)
export const IconMonitor = wrap(Monitor)
export const IconUserPlus = wrap(UserPlus)
export const IconChevronRight = wrap(ChevronRight)
export const IconChevronLeft = wrap(ChevronLeft)
export const IconMapPin = wrap(MapPin)
export const IconUser = wrap(UserRound)
export const IconClock = wrap(Clock3)
export const IconSparkles = wrap(Sparkles)
export const IconClipboardCheck = wrap(ClipboardCheck)
export const IconMail = wrap(Mail)
export const IconMessageSquare = wrap(MessageSquare)
export const IconCheck = wrap(Check)
export const IconAlert = wrap(CircleAlert)
export const IconDots = wrap(Ellipsis)

export const NextStepBadge: React.FC<{ stepKey: QueueNextStepKey }> = ({ stepKey }) => {
  switch (stepKey) {
    case 'ai_working':
      return (
        <span className="inline-flex shrink-0 items-center gap-1.5 text-sm font-medium text-[var(--ls-state-info-fg)]">
          <IconSparkles className="h-4 w-4 shrink-0" />
          <span>AI working</span>
        </span>
      )
    case 'external_reply':
      return (
        <span
          className="inline-flex shrink-0 items-center gap-1.5 text-sm font-medium"
          style={{ color: 'var(--ls-external-reply-fg)' }}
        >
          <IconMail className="h-4 w-4 shrink-0" />
          <span>External reply</span>
        </span>
      )
    case 'citizen_feedback':
      return (
        <span
          className="inline-flex shrink-0 items-center gap-1.5 text-sm font-medium"
          style={{ color: 'var(--ls-brand)' }}
        >
          <IconMessageSquare className="h-4 w-4 shrink-0" />
          <span>Citizen feedback</span>
        </span>
      )
    case 'needs_attention':
      return (
        <span className="inline-flex shrink-0 items-center gap-1.5 text-sm font-medium text-[var(--ls-state-danger-fg)]">
          <IconAlert className="h-4 w-4 shrink-0" />
          <span>Needs attention</span>
        </span>
      )
    case 'resolved':
      return (
        <span className="inline-flex shrink-0 items-center gap-1.5 text-sm font-medium text-[var(--ls-state-success-fg)]">
          <IconCheck className="h-4 w-4 shrink-0" />
          <span>Resolved</span>
        </span>
      )
    case 'officer_review':
    default:
      return (
        <span className="inline-flex shrink-0 items-center gap-1.5 text-sm font-medium text-[var(--ls-state-warning-fg)]">
          <IconClipboardCheck className="h-4 w-4 shrink-0" />
          <span>Officer review</span>
        </span>
      )
  }
}
