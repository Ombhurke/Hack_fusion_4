import type { Metadata, Viewport } from 'next'
import 'leaflet/dist/leaflet.css'
import '@geoman-io/leaflet-geoman-free/dist/leaflet-geoman.css'
import 'driver.js/dist/driver.css'
import '../index.css'
import { AppProviders } from '@/components/AppProviders'

export const metadata: Metadata = {
  title: 'LokSuno — Agentic Grievance Redressal Platform',
  description:
    'Report local civic problems, track progress, verify resolution, and stay informed across English, Hindi, and Marathi.',
  manifest: '/manifest.webmanifest',
  icons: {
    icon: [{ url: '/favicon.svg', type: 'image/svg+xml' }],
  },
}

export const viewport: Viewport = {
  width: 'device-width',
  initialScale: 1,
  themeColor: '#1d5b79',
}

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="anonymous" />
        <link
          rel="stylesheet"
          href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=Inter+Tight:wght@400;500;600;700&family=Newsreader:opsz,wght@6..72,400..600&family=Noto+Sans+Devanagari:wght@400;500;600&display=swap"
        />
      </head>
      <body suppressHydrationWarning>
        <AppProviders>{children}</AppProviders>
      </body>
    </html>
  )
}
