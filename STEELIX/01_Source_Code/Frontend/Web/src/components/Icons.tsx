import React from 'react'
import {
  Bell,
  Check,
  ChevronDown,
  ChevronLeft,
  CircleAlert,
  CircleCheck,
  CircleHelp,
  Info,
  LoaderCircle,
  LogOut,
  Mail,
  MapPin,
  Menu,
  Mic,
  Paperclip,
  Search,
  Shield,
  TriangleAlert,
  X,
  type LucideIcon,
} from 'lucide-react'
import { cn } from '../lib/cn'
import { DEFAULT_ICON_STROKE } from './icons/iconSizes'

interface IconProps {
  className?: string
  strokeWidth?: number
}

function makeIcon(LucideComponent: LucideIcon, defaultClassName = 'h-4 w-4'): React.FC<IconProps> {
  const Wrapped: React.FC<IconProps> = ({
    className = defaultClassName,
    strokeWidth = DEFAULT_ICON_STROKE,
  }) => (
    <LucideComponent
      strokeWidth={strokeWidth}
      aria-hidden={true}
      focusable={false}
      className={cn('shrink-0', className)}
    />
  )
  return Wrapped
}

export const CloseIcon = makeIcon(X)
export const SearchIcon = makeIcon(Search)
export const ChevronDownIcon = makeIcon(ChevronDown)
export const ChevronLeftIcon = makeIcon(ChevronLeft)
export const CheckIcon = makeIcon(Check)
export const InfoIcon = makeIcon(Info)
export const AlertTriangleIcon = makeIcon(TriangleAlert)
export const AlertCircleIcon = makeIcon(CircleAlert)
export const MenuIcon = makeIcon(Menu)
export const HelpCircleIcon = makeIcon(CircleHelp)
export const ShieldIcon = makeIcon(Shield)
export const MicIcon = makeIcon(Mic)
export const PaperclipIcon = makeIcon(Paperclip)
export const MapPinIcon = makeIcon(MapPin)
export const BellIcon = makeIcon(Bell)
export const CheckCircleIcon = makeIcon(CircleCheck)
export const MailIcon = makeIcon(Mail)
export const LogOutIcon = makeIcon(LogOut)

export const SpinnerIcon: React.FC<IconProps> = ({
  className = 'h-4 w-4',
  strokeWidth = DEFAULT_ICON_STROKE,
}) => (
  <LoaderCircle
    strokeWidth={strokeWidth}
    aria-hidden={true}
    focusable={false}
    className={cn('shrink-0 motion-safe:animate-spin', className)}
  />
)
