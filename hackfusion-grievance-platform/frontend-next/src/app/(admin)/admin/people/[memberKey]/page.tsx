import { AdminPeopleRouteView } from '@/components/route-wrappers/AdminRoutes'

export default async function AdminPersonDetailPage({
  params,
}: {
  params: Promise<{ memberKey: string }>
}) {
  const { memberKey } = await params
  return <AdminPeopleRouteView memberKey={memberKey} />
}
