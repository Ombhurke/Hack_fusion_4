import type { Metadata } from 'next'
import { ReceiptRouteView } from '@/components/route-wrappers/PublicRoutes'

export const dynamic = 'force-dynamic'
export const metadata: Metadata = {
  title: 'Completion Receipt & Feedback — LokSuno',
}

export default function ReceiptPage() {
  return <ReceiptRouteView />
}
