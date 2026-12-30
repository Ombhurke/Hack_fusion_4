import { AdminExecutionsRouteView } from '@/components/route-wrappers/AdminRoutes'

export default async function AdminExecutionDetailPage({
  params,
}: {
  params: Promise<{ runId: string }>
}) {
  const { runId } = await params
  return <AdminExecutionsRouteView runId={runId} />
}
