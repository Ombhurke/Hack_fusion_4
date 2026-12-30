import { OfficerWorkQueueRouteView } from '@/components/route-wrappers/OfficerRoutes'

export default async function OfficerGrievanceDetailPage({
  params,
}: {
  params: Promise<{ trackingRef: string }>
}) {
  const { trackingRef } = await params
  return <OfficerWorkQueueRouteView trackingRef={trackingRef} />
}
