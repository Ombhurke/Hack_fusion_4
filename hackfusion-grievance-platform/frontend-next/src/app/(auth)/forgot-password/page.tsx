import type { Metadata } from 'next'
import { ForgotPasswordRouteView } from '@/components/route-wrappers/AuthRoutes'

export const metadata: Metadata = {
  title: 'Account Recovery — LokSuno',
}

export default function ForgotPasswordPage() {
  return <ForgotPasswordRouteView />
}
