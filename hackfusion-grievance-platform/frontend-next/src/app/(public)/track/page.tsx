import type { Metadata } from 'next'
import { TrackRouteView } from '@/components/route-wrappers/PublicRoutes'

export const dynamic = 'force-dynamic'
export const metadata: Metadata = {
  title: 'Track Grievance — LokSuno',
}

export default function TrackPage() {
  return <TrackRouteView />
}
