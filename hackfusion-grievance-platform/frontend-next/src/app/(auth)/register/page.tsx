import type { Metadata } from 'next'
import { RegisterRouteView } from '@/components/route-wrappers/AuthRoutes'

export const metadata: Metadata = {
  title: 'Create Account — LokSuno',
}

export default function RegisterPage() {
  return <RegisterRouteView />
}
