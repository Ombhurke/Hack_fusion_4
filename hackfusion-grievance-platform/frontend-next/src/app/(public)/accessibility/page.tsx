import type { Metadata } from 'next'
import { AccessibilityRouteView } from '@/components/route-wrappers/PublicRoutes'

export const metadata: Metadata = {
  title: 'Accessibility Statement — LokSuno',
}

export default function AccessibilityPage() {
  return <AccessibilityRouteView />
}
