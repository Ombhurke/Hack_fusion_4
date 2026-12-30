'use client'

import dynamic from 'next/dynamic'
import { useSearchParams } from 'next/navigation'
import { Suspense } from 'react'
import { RouteLoadingFallback } from '@/components/next/RouteLoadingFallback'
import { navigateSpa } from '@/features/ai-support/tourEngine'
import { isRecoveryOrInviteCallbackLocation } from '@/routes/routeRegistry'

const CitizenLoginPage = dynamic(
  () => import('@/features/public/AuthPages').then((m) => ({ default: m.CitizenLoginPage })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const CitizenRegisterPage = dynamic(
  () => import('@/features/public/AuthPages').then((m) => ({ default: m.CitizenRegisterPage })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const EmailConfirmPage = dynamic(
  () => import('@/features/public/AuthPages').then((m) => ({ default: m.EmailConfirmPage })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const ForgotPasswordPage = dynamic(
  () => import('@/features/public/AuthPages').then((m) => ({ default: m.ForgotPasswordPage })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const CitizenPortal = dynamic(
  () => import('@/features/citizen-portal/CitizenPortal').then((m) => ({ default: m.CitizenPortal })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

export function LoginRouteView() {
  return <CitizenLoginPage onRedirect={navigateSpa} />
}

export function RegisterRouteView() {
  return <CitizenRegisterPage />
}

export function EmailConfirmRouteView() {
  return <EmailConfirmPage />
}

export function ForgotPasswordRouteView() {
  return <ForgotPasswordPage />
}

function AuthCallbackInner() {
  const searchParams = useSearchParams()
  const qs = searchParams?.toString() ?? ''
  const search = qs ? `?${qs}` : ''
  const hash = typeof window !== 'undefined' ? window.location.hash : ''

  if (isRecoveryOrInviteCallbackLocation('/auth/callback', search, hash)) {
    return <ForgotPasswordPage />
  }
  return <CitizenPortal />
}

export function AuthCallbackRouteView() {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <AuthCallbackInner />
    </Suspense>
  )
}
