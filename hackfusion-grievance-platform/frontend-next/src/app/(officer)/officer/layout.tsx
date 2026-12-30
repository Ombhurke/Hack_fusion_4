import { OfficerLayoutGuard } from '@/components/route-wrappers/OfficerRoutes'

export const dynamic = 'force-dynamic'

export default function OfficerLayout({ children }: { children: React.ReactNode }) {
  return <OfficerLayoutGuard>{children}</OfficerLayoutGuard>
}
