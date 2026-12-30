import type { Metadata } from 'next'
import { ContractorRouteView } from '@/components/route-wrappers/PublicRoutes'

export const metadata: Metadata = {
  title: 'Field Task Portal — LokSuno',
}

export default function ContractorRootPage() {
  return <ContractorRouteView />
}
