import type { Metadata } from 'next'
import { TraceRouteView } from '@/components/route-wrappers/PublicRoutes'

export const dynamic = 'force-dynamic'
export const metadata: Metadata = {
  title: 'Redacted Execution Trace — LokSuno',
}

export default async function TracePage({
  params,
}: {
  params: Promise<{ shareToken: string }>
}) {
  const { shareToken } = await params
  return <TraceRouteView shareToken={shareToken} />
}
