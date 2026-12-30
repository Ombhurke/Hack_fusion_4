import type { Metadata } from 'next'
import { HelpRouteView } from '@/components/route-wrappers/PublicRoutes'

export const metadata: Metadata = {
  title: 'Help & Support — LokSuno',
}

export default function HelpPage() {
  return <HelpRouteView />
}
