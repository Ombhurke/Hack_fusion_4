import React from 'react'
import {
  AlarmClock,
  ArrowUpRight,
  BadgeCheck,
  Ban,
  CheckCheck,
  CircleAlert,
  CircleCheck,
  CircleDashed,
  CircleHelp,
  CirclePause,
  CircleX,
  Clock3,
  FilePenLine,
  Inbox,
  RotateCcw,
  ScanSearch,
  Send,
  TriangleAlert,
  UserCheck,
} from 'lucide-react'
import { cn } from '../../lib/cn'
import type { BadgeTone } from '../ui/statusTokens'
import { DEFAULT_ICON_STROKE } from './iconSizes'

export const StatusIcon: React.FC<{
  canonicalStatus: string
  className?: string
  strokeWidth?: number
}> = ({ canonicalStatus, className = 'h-3.5 w-3.5', strokeWidth = DEFAULT_ICON_STROKE }) => {
  const props = {
    'aria-hidden': true as const,
    focusable: false as const,
    strokeWidth,
    className: cn('shrink-0', className),
  }

  switch (canonicalStatus.toUpperCase()) {
    case 'DRAFT':
      return <FilePenLine {...props} />
    case 'SUBMITTED':
      return <Send {...props} />
    case 'RECEIVED':
      return <Inbox {...props} />
    case 'PENDING':
    case 'TRIAGE_PENDING':
      return <Clock3 {...props} />
    case 'NEEDS_CLARIFICATION':
    case 'CRITICAL':
      return <TriangleAlert {...props} />
    case 'ASSIGNED':
      return <UserCheck {...props} />
    case 'IN_PROGRESS':
      return <CircleDashed {...props} />
    case 'UNDER_REVIEW':
    case 'RESOLUTION_PENDING_REVIEW':
      return <ScanSearch {...props} />
    case 'VERIFIED':
      return <BadgeCheck {...props} />
    case 'RESOLVED':
      return <CircleCheck {...props} />
    case 'COMPLETED':
    case 'CLOSED':
      return <CheckCheck {...props} />
    case 'REJECTED':
      return <CircleX {...props} />
    case 'OVERDUE':
      return <AlarmClock {...props} />
    case 'ESCALATED':
      return <ArrowUpRight {...props} />
    case 'ON_HOLD':
      return <CirclePause {...props} />
    case 'REOPENED':
      return <RotateCcw {...props} />
    case 'BLOCKED':
      return <Ban {...props} />
    default:
      return <CircleHelp {...props} />
  }
}

export const ToneIcon: React.FC<{
  tone: BadgeTone
  className?: string
  strokeWidth?: number
}> = ({ tone, className = 'h-3.5 w-3.5', strokeWidth = DEFAULT_ICON_STROKE }) => {
  const props = {
    'aria-hidden': true as const,
    focusable: false as const,
    strokeWidth,
    className: cn('shrink-0', className),
  }

  switch (tone) {
    case 'success':
      return <CircleCheck {...props} />
    case 'warning':
      return <TriangleAlert {...props} />
    case 'danger':
      return <CircleAlert {...props} />
    case 'info':
      return <CircleDashed {...props} />
    default:
      return <Clock3 {...props} />
  }
}
