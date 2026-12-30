'use client'
import React, { useEffect, useRef } from 'react'
import { useAccessibility } from '../../accessibility/accessibilityContextState'
import { PublicLayout } from '../../layouts/PublicLayout'
import { BeforeAfter } from './landing/BeforeAfter'
import { CityStage } from './landing/CityStage'
import { LandingFooter } from './landing/LandingFooter'
import { startPageMotion } from './landing/pageMotion'
import { ServiceBento } from './landing/ServiceBento'
import { TrustLayers } from './landing/TrustLayers'
import './landing/landing.css'

export const HaldenLandingPage: React.FC = () => {
  const page = useRef<HTMLDivElement>(null)
  const { effectiveReducedMotion } = useAccessibility()

  useEffect(() => {
    if (!page.current || effectiveReducedMotion || typeof window.matchMedia !== 'function') return
    return startPageMotion(page.current)
  }, [effectiveReducedMotion])

  // The page loads lazily, so the browser looked for the target before it was there.
  useEffect(() => {
    if (window.location.hash) document.getElementById(window.location.hash.slice(1))?.scrollIntoView()
  }, [])

  return (
    <div ref={page} className="ld-page">
      <PublicLayout activePath="/" footer={<LandingFooter />}>
        <CityStage />
        <ServiceBento />
        <BeforeAfter />
        <TrustLayers />
      </PublicLayout>
    </div>
  )
}
