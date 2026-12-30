'use client'

import dynamic from 'next/dynamic'
import { usePathname, useSearchParams } from 'next/navigation'
import { Suspense } from 'react'
import { RouteLoadingFallback } from '@/components/next/RouteLoadingFallback'

const CitizenRouteGuard = dynamic(
  () =>
    import('@/features/citizen-portal/CitizenRouteGuard').then((m) => ({
      default: m.CitizenRouteGuard,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const CitizenPortal = dynamic(
  () =>
    import('@/features/citizen-portal/CitizenPortal').then((m) => ({
      default: m.CitizenPortal,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const CitizenAssistantPage = dynamic(
  () =>
    import('@/features/citizen-portal/CitizenAssistantPage').then((m) => ({
      default: m.CitizenAssistantPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const CitizenMapPage = dynamic(
  () =>
    import('@/features/citizen-portal/CitizenMapPage').then((m) => ({
      default: m.CitizenMapPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

const CitizenSettingsPage = dynamic(
  () =>
    import('@/features/citizen-portal/CitizenSettingsPage').then((m) => ({
      default: m.CitizenSettingsPage,
    })),
  { ssr: false, loading: () => <RouteLoadingFallback /> },
)

function useCurrentFullPath(): string {
  const pathname = usePathname() || '/portal'
  const searchParams = useSearchParams()
  const qs = searchParams?.toString() ?? ''
  return qs ? `${pathname}?${qs}` : pathname
}

export function CitizenPortalRouteView() {
  return <CitizenPortal />
}

function CitizenAssistantInner({ initialVoiceMode }: { initialVoiceMode?: boolean }) {
  const fullPath = useCurrentFullPath()
  return (
    <CitizenRouteGuard currentPath={fullPath}>
      <CitizenAssistantPage initialVoiceMode={Boolean(initialVoiceMode)} />
    </CitizenRouteGuard>
  )
}

export function CitizenAssistantRouteView({ initialVoiceMode }: { initialVoiceMode?: boolean }) {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <CitizenAssistantInner initialVoiceMode={initialVoiceMode} />
    </Suspense>
  )
}

function CitizenMapInner() {
  const fullPath = useCurrentFullPath()
  return (
    <CitizenRouteGuard currentPath={fullPath}>
      <CitizenMapPage />
    </CitizenRouteGuard>
  )
}

export function CitizenMapRouteView() {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <CitizenMapInner />
    </Suspense>
  )
}

function CitizenSettingsInner() {
  const fullPath = useCurrentFullPath()
  return (
    <CitizenRouteGuard currentPath={fullPath}>
      <CitizenSettingsPage />
    </CitizenRouteGuard>
  )
}

export function CitizenSettingsRouteView() {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <CitizenSettingsInner />
    </Suspense>
  )
}

function CitizenPortalSettingsInner() {
  const searchParams = useSearchParams()
  const fullPath = useCurrentFullPath()
  if (searchParams?.get('section') === 'profile') {
    return <CitizenPortal />
  }
  return (
    <CitizenRouteGuard currentPath={fullPath}>
      <CitizenSettingsPage />
    </CitizenRouteGuard>
  )
}

export function CitizenPortalSettingsRouteView() {
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <CitizenPortalSettingsInner />
    </Suspense>
  )
}
