import type { Metadata } from 'next'
import { ContractorRouteView } from '@/components/route-wrappers/PublicRoutes'

export const metadata: Metadata = {
  title: 'Respond to Field Task — LokSuno',
}

export default function ContractorRespondPage() {
  return <ContractorRouteView />
}
