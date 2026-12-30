import { ServicesRouteView } from '@/components/route-wrappers/PublicRoutes'

export default async function ServiceDetailPage({
  params,
}: {
  params: Promise<{ slug: string }>
}) {
  const { slug } = await params
  return <ServicesRouteView slug={slug} />
}
