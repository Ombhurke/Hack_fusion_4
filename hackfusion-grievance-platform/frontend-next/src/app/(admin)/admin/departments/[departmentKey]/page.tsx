import { AdminDepartmentDetailRouteView } from '@/components/route-wrappers/AdminRoutes'

export default async function AdminDepartmentDetailPage({
  params,
}: {
  params: Promise<{ departmentKey: string }>
}) {
  const { departmentKey } = await params
  return <AdminDepartmentDetailRouteView departmentKey={departmentKey} />
}
