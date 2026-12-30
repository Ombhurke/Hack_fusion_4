import type { Metadata } from 'next'
import { LoginRouteView } from '@/components/route-wrappers/AuthRoutes'

export const metadata: Metadata = {
  title: 'Sign In — LokSuno',
}

export default function LoginPage() {
  return <LoginRouteView />
}
