import type { Metadata } from 'next'
import { TermsRouteView } from '@/components/route-wrappers/PublicRoutes'

export const metadata: Metadata = {
  title: 'Terms of Use — LokSuno',
}

export default function TermsPage() {
  return <TermsRouteView />
}
