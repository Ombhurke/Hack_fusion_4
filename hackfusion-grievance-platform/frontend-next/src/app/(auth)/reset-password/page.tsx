import type { Metadata } from 'next'
import { ForgotPasswordRouteView } from '@/components/route-wrappers/AuthRoutes'

export const metadata: Metadata = {
  title: 'Set New Password — LokSuno',
}

export default function ResetPasswordPage() {
  return <ForgotPasswordRouteView />
}
