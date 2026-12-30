import type { Metadata } from 'next'
import { EmailConfirmRouteView } from '@/components/route-wrappers/AuthRoutes'

export const metadata: Metadata = {
  title: 'Email Confirmation — LokSuno',
}

export default function EmailConfirmPage() {
  return <EmailConfirmRouteView />
}
