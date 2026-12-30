import type { Metadata } from 'next'
import { PrivacyRouteView } from '@/components/route-wrappers/PublicRoutes'

export const metadata: Metadata = {
  title: 'Privacy & DPDP Policy — LokSuno',
}

export default function PrivacyPage() {
  return <PrivacyRouteView />
}
