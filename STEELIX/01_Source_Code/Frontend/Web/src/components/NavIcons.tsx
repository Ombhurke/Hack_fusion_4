import React from 'react'
import {
  Activity,
  Award,
  BarChart3,
  Bot,
  BriefcaseBusiness,
  Building2,
  CalendarDays,
  ChartNoAxesCombined,
  ClipboardList,
  FilePlus2,
  History,
  House,
  Inbox,
  LayoutDashboard,
  LayoutGrid,
  ListTree,
  MapPin,
  Network,
  Pencil,
  Radio,
  Settings2,
  ShieldCheck,
  Timer,
  TrendingUp,
  UserRound,
  Users,
  type LucideIcon,
} from 'lucide-react'
import { DEFAULT_ICON_STROKE, ICON_SIZE } from './icons/iconSizes'

const makeNavIcon = (Icon: LucideIcon) => {
  const NavIcon: React.FC<{ className?: string }> = ({ className = '' }) => (
    <Icon
      size={ICON_SIZE.nav}
      strokeWidth={DEFAULT_ICON_STROKE}
      aria-hidden={true}
      focusable={false}
      className={`h-[18px] w-[18px] shrink-0 ${className}`.trim()}
    />
  )
  return NavIcon
}

export const NavIconHome = makeNavIcon(House)
export const NavIconDashboard = makeNavIcon(LayoutDashboard)
export const NavIconPlusSquare = makeNavIcon(FilePlus2)
export const NavIconList = makeNavIcon(ClipboardList)
export const NavIconUser = makeNavIcon(UserRound)
export const NavIconAssistant = makeNavIcon(Bot)
export const NavIconMapPin = makeNavIcon(MapPin)
export const NavIconSettings = makeNavIcon(Settings2)
export const NavIconInbox = makeNavIcon(Inbox)
export const NavIconPriority = makeNavIcon(Timer)
export const NavIconWorkload = makeNavIcon(BarChart3)
export const NavIconCalendar = makeNavIcon(CalendarDays)
export const NavIconWorkOrder = makeNavIcon(BriefcaseBusiness)
export const NavIconPerformance = makeNavIcon(ChartNoAxesCombined)
export const NavIconPivot = makeNavIcon(LayoutGrid)
export const NavIconScorecard = makeNavIcon(Award)
export const NavIconTrends = makeNavIcon(TrendingUp)
export const NavIconEdit = makeNavIcon(Pencil)
export const NavIconAudit = makeNavIcon(History)
export const NavIconUsers = makeNavIcon(Users)
export const NavIconBuilding = makeNavIcon(Building2)
export const NavIconActivity = makeNavIcon(Activity)
export const NavIconShieldCheck = makeNavIcon(ShieldCheck)
export const NavIconLiveOffice = makeNavIcon(Radio)
export const NavIconExecutions = makeNavIcon(ListTree)
export const NavIconNetwork = makeNavIcon(Network)
