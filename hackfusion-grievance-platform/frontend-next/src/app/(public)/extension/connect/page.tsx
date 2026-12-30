import type { Metadata } from 'next'
import { ExtensionConnectRouteView } from '@/components/route-wrappers/PublicRoutes'

export const dynamic = 'force-dynamic'
export const metadata: Metadata = {
  title: 'Connect Extension — LokSuno',
}

export default function ExtensionConnectPage() {
  return <ExtensionConnectRouteView />
}
