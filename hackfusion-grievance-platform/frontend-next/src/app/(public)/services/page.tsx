import type { Metadata } from 'next'
import { ServicesRouteView } from '@/components/route-wrappers/PublicRoutes'

export const metadata: Metadata = {
  title: 'Civic Services Directory — LokSuno',
}

export default function ServicesPage() {
  return <ServicesRouteView />
}
