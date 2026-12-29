import React, { Suspense, lazy, useEffect, useRef, useState } from 'react'
import gsap from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import { EcosystemWorkflowDiagram } from '../../components/EcosystemWorkflowDiagram'
import { TrustGovernanceShowcase } from '../../components/TrustGovernanceShowcase'
import { PublicLayout } from '../../layouts/PublicLayout'
import { buildLoginUrlWithReturn } from '../../routes/routeRegistry'
import { navigateSpa } from '../ai-support/tourEngine'
import { SERVICE_CATALOG } from './serviceCatalog'
import { ServiceCategoryIcon } from './ServicesDirectoryPage'
import './LandingMotion.css'

gsap.registerPlugin(ScrollTrigger)

const SmartCityScene3D = lazy(() => import('../../components/SmartCityScene3D'))

const SERVICE_DESCRIPTIONS: Record<string, string> = {
  'water-supply': 'Pipeline leakage, irregular supply, low pressure, and water quality concerns.',
  'roads-transport': 'Potholes, damaged road surfaces, waterlogging, and traffic infrastructure.',
  sanitation: 'Garbage collection, open dumping, overflowing bins, and street cleanliness.',
  'street-lighting': 'Non-working streetlights, dark stretches, and exposed electrical hazards.',
  environment: 'Fallen trees, park upkeep, drainage overflow, and local pollution.',
  'animal-welfare': 'Stray animal hazards, rescue assistance, and public safety support.',
}

const SERVICE_META: Record<string, { code: string; tag: string }> = {
  'water-supply': { code: 'WTR', tag: 'Utilities' },
  'roads-transport': { code: 'RDS', tag: 'Infrastructure' },
  sanitation: { code: 'SAN', tag: 'Public Health' },
  'street-lighting': { code: 'ELC', tag: 'Energy' },
  environment: { code: 'ENV', tag: 'Sustainability' },
  'animal-welfare': { code: 'ANM', tag: 'Civic Care' },
}

const MARQUEE_HIGHLIGHTS = [
  'Water Supply',
  'Roads',
  'Sanitation',
  'Electricity',
  'Street Lighting',
  'Public Safety',
  'Smart Governance',
]

const HERO_WORDS = ['Your', 'Concerns', 'Deserve', 'Action.']

const SmartCityLoader: React.FC = () => (
  <div className="relative flex h-[340px] w-full items-center justify-center overflow-hidden rounded-3xl border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]/85 sm:h-[420px] lg:h-[470px]">
    <div className="ls-grid-bg absolute inset-0 opacity-70" aria-hidden="true" />
    <div className="relative flex flex-col items-center gap-3 text-center">
      <div className="h-10 w-10 animate-spin rounded-full border-2 border-[var(--ls-divider)] border-t-[var(--ls-brand)]" />
      <p className="font-mono text-[11px] font-semibold uppercase tracking-widest text-[var(--ls-brand)]">
        Initializing 3D Smart City…
      </p>
    </div>
  </div>
)

export const HaldenLandingPage: React.FC = () => {
  const pageRef = useRef<HTMLDivElement | null>(null)
  const [quickRef, setQuickRef] = useState('')
  const [trackError, setTrackError] = useState<string | null>(null)

  useEffect(() => {
    const root = pageRef.current
    if (!root || typeof window === 'undefined') return

    const reducedMotion =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    if (reducedMotion) return

    const ctx = gsap.context(() => {
      // 1. Staggered kinetic word-by-word hero headline reveal
      gsap.from('.ls-hero-word', {
        yPercent: 112,
        opacity: 0,
        duration: 0.85,
        ease: 'power4.out',
        stagger: 0.085,
      })

      // 2. Hero eyebrow, subcopy, and CTA smooth entrance
      gsap.from('.ls-hero-fade', {
        y: 22,
        opacity: 0,
        duration: 0.75,
        ease: 'power3.out',
        stagger: 0.1,
        delay: 0.14,
      })

      // 3. 3D scene entrance scale-in
      gsap.from('.ls-hero-city', {
        scale: 0.94,
        y: 28,
        opacity: 0,
        duration: 1.0,
        ease: 'power3.out',
        delay: 0.18,
      })

      // 4. Scroll-linked differential parallax on hero layers
      gsap.to('.ls-hero-copy-parallax', {
        y: -48,
        ease: 'none',
        scrollTrigger: {
          trigger: '.ls-hero-section',
          start: 'top top',
          end: 'bottom top',
          scrub: 0.6,
        },
      })

      gsap.to('.ls-hero-city-parallax', {
        y: 36,
        scale: 0.97,
        ease: 'none',
        scrollTrigger: {
          trigger: '.ls-hero-section',
          start: 'top top',
          end: 'bottom top',
          scrub: 0.6,
        },
      })

      // 5. Scroll-triggered section scale & depth reveals
      gsap.utils.toArray<HTMLElement>('.ls-scroll-section').forEach((section) => {
        gsap.from(section, {
          y: 34,
          scale: 0.985,
          opacity: 0,
          duration: 0.8,
          ease: 'power3.out',
          scrollTrigger: {
            trigger: section,
            start: 'top 84%',
            once: true,
          },
        })
      })

      // 6. Staggered interactive service cards
      gsap.from('.ls-service-card-pro', {
        y: 28,
        opacity: 0,
        duration: 0.65,
        ease: 'power3.out',
        stagger: 0.075,
        scrollTrigger: {
          trigger: '.ls-services-grid',
          start: 'top 82%',
          once: true,
        },
      })

      // 7. Timeline steps staggered entrance
      gsap.from('.ls-step-item', {
        y: 24,
        opacity: 0,
        duration: 0.65,
        ease: 'power3.out',
        stagger: 0.14,
        scrollTrigger: {
          trigger: '.ls-steps-grid',
          start: 'top 82%',
          once: true,
        },
      })
    }, root)

    return () => ctx.revert()
  }, [])

  const handleQuickTrack = (e: React.FormEvent) => {
    e.preventDefault()
    const trimmed = quickRef.trim()
    if (!trimmed) {
      setTrackError('Please enter a tracking reference (e.g. LS-2026-1042) to check status.')
      return
    }
    setTrackError(null)
    navigateSpa(`/track?ref=${encodeURIComponent(trimmed)}`)
  }

  const handleOpenGuestSahayak = () => {
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('loksuno:open-sahayak'))
    }
  }

  const marqueeTrack = [...MARQUEE_HIGHLIGHTS, ...MARQUEE_HIGHLIGHTS, ...MARQUEE_HIGHLIGHTS]

  return (
    <PublicLayout activePath="/">
      <div ref={pageRef}>
        {/* 1. HERO SECTION — True 3D Isometric Smart City + Kinetic Typography */}
        <section className="ls-hero-section relative overflow-hidden border-b border-[var(--ls-divider)]">
          {/* Subtle architectural background layers */}
          <div className="ls-grid-bg pointer-events-none absolute inset-0 opacity-60" aria-hidden="true" />
          <div
            aria-hidden="true"
            className="ls-ambient-orb pointer-events-none absolute -right-24 -top-24 h-[420px] w-[420px] rounded-full bg-[var(--ls-brand)]/10 blur-3xl"
          />
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -bottom-24 left-12 h-[280px] w-[280px] rounded-full bg-[var(--ls-state-info-fg)]/10 blur-3xl"
          />

          <div className="relative mx-auto w-full max-w-[1440px] px-4 py-10 sm:px-6 sm:py-14 lg:px-8 lg:py-16">
            <div className="grid grid-cols-1 items-center gap-10 lg:grid-cols-12 lg:gap-10">
              {/* Left: Editorial headline + CTAs */}
              <div className="ls-hero-copy-parallax space-y-6 lg:col-span-5">
                <p className="ls-hero-fade inline-flex items-center gap-2 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)]/90 px-3.5 py-1.5 text-[11px] font-semibold uppercase tracking-widest text-[var(--ls-brand)] shadow-2xs backdrop-blur-sm">
                  <span className="h-2 w-2 rounded-full bg-[var(--ls-brand)]" />
                  <span>Civic Grievance Intelligence</span>
                </p>

                <h1 className="ls-serif text-4xl font-semibold tracking-tight text-[var(--ls-ink)] sm:text-5xl sm:leading-[1.06] lg:text-[58px]">
                  {HERO_WORDS.map((word) => (
                    <span key={word} className="ls-word-mask mr-[0.22em]">
                      <span className="ls-hero-word">{word}</span>
                    </span>
                  ))}
                </h1>

                <p className="ls-hero-fade max-w-lg text-base leading-relaxed text-[var(--ls-ink-secondary)]">
                  LokSuno connects citizens directly with municipal departments, guides multilingual
                  grievance filing with Sahayak AI, and tracks every resolution with verified field
                  evidence.
                </p>

                <div className="ls-hero-fade flex flex-wrap items-center gap-3 pt-1">
                  <a
                    href={buildLoginUrlWithReturn('/portal/report')}
                    className="group inline-flex min-h-12 items-center gap-2.5 rounded-full bg-[var(--ls-brand)] px-6 py-3 text-sm font-semibold text-[var(--ls-on-brand)] shadow-[0_12px_28px_-10px_rgba(29,91,121,0.55)] transition-all hover:-translate-y-0.5 hover:bg-[var(--ls-brand-hover)] hover:shadow-[0_16px_32px_-12px_rgba(29,91,121,0.65)]"
                  >
                    <span>Report an Issue</span>
                    <span aria-hidden="true" className="transition-transform group-hover:translate-x-1">
                      →
                    </span>
                  </a>
                  <button
                    type="button"
                    onClick={handleOpenGuestSahayak}
                    className="inline-flex min-h-12 items-center gap-2 rounded-full border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-6 py-3 text-sm font-semibold text-[var(--ls-ink)] shadow-2xs transition-all hover:-translate-y-0.5 hover:border-[var(--ls-brand)] hover:bg-[var(--ls-hover)]"
                  >
                    <svg
                      viewBox="0 0 20 20"
                      className="h-4 w-4 text-[var(--ls-brand)]"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth={1.8}
                      aria-hidden="true"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        d="M10 3l1.6 4.4L16 9l-4.4 1.6L10 15l-1.6-4.4L4 9l4.4-1.6L10 3Z"
                      />
                    </svg>
                    <span>Ask Sahayak</span>
                  </button>
                </div>

                {/* Compact verified capability strip (no fabricated stats) */}
                <div className="ls-hero-fade flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-[var(--ls-divider)] pt-4 text-xs text-[var(--ls-muted)]">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-1.5 w-1.5 rounded-full bg-[var(--ls-state-success-fg)]" />
                    English · हिंदी · मराठी
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-1.5 w-1.5 rounded-full bg-[var(--ls-brand)]" />
                    Real-time Reference Tracking
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-1.5 w-1.5 rounded-full bg-[var(--ls-state-warning-fg)]" />
                    Officer-Verified Closure
                  </span>
                </div>
              </div>

              {/* Right: True Lazy-Loaded Three.js WebGL Isometric Smart City */}
              <div className="ls-hero-city ls-hero-city-parallax lg:col-span-7">
                <Suspense fallback={<SmartCityLoader />}>
                  <SmartCityScene3D />
                </Suspense>
              </div>
            </div>
          </div>
        </section>

        {/* 2. CONTINUOUS ANIMATED CIVIC MARQUEE */}
        <div
          className="ls-marquee-wrap overflow-hidden border-b border-[var(--ls-divider)] bg-[var(--ls-surface)] py-3.5"
          aria-label="Civic service categories and platform highlights"
        >
          <div className="ls-marquee-track items-center gap-8 text-xs font-semibold uppercase tracking-widest text-[var(--ls-ink-secondary)] sm:text-[13px]">
            {marqueeTrack.map((item, idx) => (
              <span key={`${item}-${idx}`} className="inline-flex shrink-0 items-center gap-8">
                <span>{item}</span>
                <span aria-hidden="true" className="text-[var(--ls-brand)]">
                  ◆
                </span>
              </span>
            ))}
          </div>
        </div>

        {/* 3. LIVE GRIEVANCE TRACKING BAR */}
        <section className="ls-scroll-section mx-auto w-full max-w-[1440px] px-4 py-8 sm:px-6 lg:px-8">
          <div className="relative overflow-hidden rounded-3xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 shadow-[0_18px_45px_-28px_rgba(18,38,58,0.22)] sm:p-6">
            <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
              <div className="flex items-start gap-3.5">
                <span className="mt-0.5 inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] text-[var(--ls-brand)] shadow-2xs">
                  <svg viewBox="0 0 20 20" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
                    <circle cx="9" cy="9" r="5.5" />
                    <path d="M13.5 13.5 17 17" strokeLinecap="round" />
                  </svg>
                </span>
                <div>
                  <h2 className="text-base font-semibold text-[var(--ls-ink)]">
                    Already reported an issue?
                  </h2>
                  <p className="text-xs text-[var(--ls-muted)] sm:text-sm">
                    Enter your tracking reference ID to inspect live workflow progress and timeline.
                  </p>
                </div>
              </div>

              <div className="w-full lg:max-w-md">
                <form onSubmit={handleQuickTrack} className="flex flex-col gap-2 sm:flex-row">
                  <label htmlFor="home-track-ref" className="sr-only">
                    Tracking reference
                  </label>
                  <input
                    id="home-track-ref"
                    type="text"
                    value={quickRef}
                    onChange={(e) => {
                      setQuickRef(e.target.value)
                      if (trackError) setTrackError(null)
                    }}
                    placeholder="e.g. LS-2026-1042"
                    className="min-h-11 flex-1 rounded-xl border border-[var(--ls-border-strong)] bg-[var(--ls-canvas)] px-3.5 py-2 font-mono text-sm text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)] transition focus:border-[var(--ls-brand)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-focus-ring)]/20"
                  />
                  <button
                    type="submit"
                    className="min-h-11 shrink-0 rounded-xl bg-[var(--ls-brand)] px-5 py-2.5 text-sm font-semibold text-[var(--ls-on-brand)] transition hover:bg-[var(--ls-brand-hover)]"
                  >
                    Check Status
                  </button>
                </form>
                {trackError ? (
                  <p role="alert" className="mt-1.5 text-xs font-medium text-[var(--ls-danger)]">
                    {trackError}
                  </p>
                ) : null}
              </div>
            </div>
          </div>
        </section>

        {/* 4. SOPHISTICATED INTERACTIVE SERVICE CARDS */}
        <section className="mx-auto w-full max-w-[1440px] space-y-7 px-4 py-12 sm:px-6 lg:px-8 lg:py-16">
          <div className="ls-scroll-section flex flex-wrap items-end justify-between gap-4">
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-widest text-[var(--ls-brand)]">
                Civic Services
              </p>
              <h2 className="ls-serif mt-1 text-3xl font-semibold tracking-tight text-[var(--ls-ink)] sm:text-4xl">
                Every municipal service, structured.
              </h2>
              <p className="mt-1.5 max-w-xl text-sm text-[var(--ls-muted)]">
                Reference category directory. Authoritative department routing and SLA targets are
                confirmed after sign-in.
              </p>
            </div>
            <a
              href="/services"
              className="inline-flex items-center gap-1.5 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-4 py-2 text-xs font-semibold text-[var(--ls-brand)] transition hover:border-[var(--ls-brand)] hover:bg-[var(--ls-surface-subtle)]"
            >
              <span>View all services</span>
              <span aria-hidden="true">→</span>
            </a>
          </div>

          <div className="ls-services-grid grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
            {SERVICE_CATALOG.map((svc) => {
              const meta = SERVICE_META[svc.slug] || { code: 'SVC', tag: 'Municipal' }
              return (
                <a
                  key={svc.slug}
                  href={`/services/${svc.slug}`}
                  className="ls-service-card-pro group flex flex-col justify-between rounded-3xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6"
                >
                  {/* Layered subtle blueprint corner */}
                  <div
                    aria-hidden="true"
                    className="ls-grid-bg pointer-events-none absolute right-0 top-0 h-28 w-28 opacity-45 [mask-image:radial-gradient(circle_at_top_right,black,transparent_75%)]"
                  />

                  <div className="relative z-10">
                    <div className="flex items-start justify-between gap-3">
                      <span className="ls-service-pedestal inline-flex h-12 w-12 items-center justify-center rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] text-[var(--ls-brand)] shadow-xs group-hover:bg-[var(--ls-brand)] group-hover:text-[var(--ls-on-brand)]">
                        <ServiceCategoryIcon slug={svc.slug} />
                      </span>
                      <div className="text-right">
                        <span className="block font-mono text-[10px] font-bold tracking-widest text-[var(--ls-brand)]">
                          {meta.code}
                        </span>
                        <span className="mt-0.5 inline-block rounded-full border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-2 py-0.5 text-[10px] font-medium text-[var(--ls-muted)]">
                          {meta.tag}
                        </span>
                      </div>
                    </div>

                    <h3 className="mt-5 text-lg font-semibold tracking-tight text-[var(--ls-ink)] transition-colors group-hover:text-[var(--ls-brand)]">
                      {svc.categoryName}
                    </h3>
                    <p className="mt-1.5 text-sm leading-relaxed text-[var(--ls-muted)]">
                      {SERVICE_DESCRIPTIONS[svc.slug] ||
                        'Submit and track issues under this municipal service category.'}
                    </p>
                  </div>

                  <div className="relative z-10 mt-6 flex items-center justify-between border-t border-[var(--ls-divider)]/70 pt-3.5 text-xs font-semibold text-[var(--ls-brand)]">
                    <span>Explore category</span>
                    <span
                      aria-hidden="true"
                      className="inline-flex h-7 w-7 items-center justify-center rounded-full border border-[var(--ls-divider)] bg-[var(--ls-canvas)] transition-all group-hover:translate-x-1 group-hover:border-[var(--ls-brand)] group-hover:bg-[var(--ls-brand)] group-hover:text-[var(--ls-on-brand)]"
                    >
                      →
                    </span>
                  </div>
                </a>
              )
            })}
          </div>
        </section>

        {/* 5. CONNECTED ECOSYSTEM — Animated 7-Node Workflow Diagram */}
        <section className="ls-scroll-section border-y border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]/55 py-14 lg:py-18">
          <div className="mx-auto w-full max-w-[1440px] space-y-8 px-4 sm:px-6 lg:px-8">
            <div className="flex flex-wrap items-end justify-between gap-4">
              <div className="max-w-2xl">
                <p className="text-[11px] font-semibold uppercase tracking-widest text-[var(--ls-brand)]">
                  Connected Ecosystem
                </p>
                <h2 className="ls-serif mt-1 text-3xl font-semibold tracking-tight text-[var(--ls-ink)] sm:text-4xl">
                  From citizen report to verified resolution.
                </h2>
                <p className="mt-1.5 text-sm leading-relaxed text-[var(--ls-ink-secondary)]">
                  Explore how every hand-off connects inside one accountable pipeline. Select any
                  node below to inspect its role.
                </p>
              </div>
              <span className="inline-flex items-center gap-2 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-1.5 font-mono text-[11px] font-semibold text-[var(--ls-brand)]">
                <span className="h-2 w-2 rounded-full bg-[var(--ls-state-success-fg)]" />
                7 Connected Stages
              </span>
            </div>

            <EcosystemWorkflowDiagram />
          </div>
        </section>

        {/* 6. HOW IT WORKS — Clean 3-Stage Editorial Timeline */}
        <section
          id="how-it-works"
          className="ls-scroll-section mx-auto w-full max-w-[1440px] space-y-10 px-4 py-14 sm:px-6 lg:px-8 lg:py-18"
        >
          <div className="max-w-xl">
            <p className="text-[11px] font-semibold uppercase tracking-widest text-[var(--ls-brand)]">
              How It Works
            </p>
            <h2 className="ls-serif mt-1 text-3xl font-semibold tracking-tight text-[var(--ls-ink)] sm:text-4xl">
              Three steps, zero guesswork.
            </h2>
          </div>

          <div className="ls-steps-grid relative grid grid-cols-1 gap-8 md:grid-cols-3">
            <div
              aria-hidden="true"
              className="pointer-events-none absolute left-10 right-10 top-6 hidden h-px bg-gradient-to-r from-[var(--ls-brand)]/40 via-[var(--ls-divider)] to-[var(--ls-brand)]/40 md:block"
            />
            {[
              {
                step: '01',
                title: 'Report Your Issue',
                desc: 'Describe the issue through Sahayak AI or the structured manual form in English, Hindi, or Marathi.',
              },
              {
                step: '02',
                title: 'Intelligent Department Review',
                desc: 'Policy rules route your case to the right department while authorized officers oversee priority and assignment.',
              },
              {
                step: '03',
                title: 'Track the Resolution',
                desc: 'Follow live timeline updates, inspect resolution evidence, and confirm or dispute the final outcome.',
              },
            ].map((item) => (
              <div key={item.step} className="ls-step-item relative flex gap-4 md:flex-col md:gap-4">
                <span className="relative z-10 inline-flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl border border-[var(--ls-brand)]/35 bg-[var(--ls-surface)] font-mono text-sm font-bold text-[var(--ls-brand)] shadow-xs">
                  {item.step}
                </span>
                <div className="space-y-1.5">
                  <h3 className="text-lg font-semibold text-[var(--ls-ink)]">{item.title}</h3>
                  <p className="text-sm leading-relaxed text-[var(--ls-muted)]">{item.desc}</p>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* 7. TRUST & GOVERNANCE — Layered Editorial Visual Composition */}
        <section className="ls-scroll-section border-y border-[var(--ls-divider)] bg-[var(--ls-surface)] py-14 lg:py-20">
          <div className="mx-auto w-full max-w-[1440px] px-4 sm:px-6 lg:px-8">
            <TrustGovernanceShowcase />
          </div>
        </section>

        {/* 8. FINAL CTA */}
        <section className="ls-scroll-section mx-auto w-full max-w-[1440px] px-4 py-14 sm:px-6 lg:px-8 lg:py-20">
          <div className="relative overflow-hidden rounded-[2rem] border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-6 py-14 text-center shadow-[0_24px_60px_-32px_rgba(18,38,58,0.22)] sm:px-12">
            <div className="ls-grid-bg pointer-events-none absolute inset-0 opacity-60" aria-hidden="true" />
            <div className="relative z-10 mx-auto max-w-2xl">
              <p className="text-[11px] font-semibold uppercase tracking-widest text-[var(--ls-brand)]">
                Take Action
              </p>
              <h2 className="ls-serif mt-2 text-3xl font-semibold tracking-tight text-[var(--ls-ink)] sm:text-5xl">
                Better Cities Begin With Voices Being Heard.
              </h2>
              <p className="mx-auto mt-4 max-w-xl text-sm leading-relaxed text-[var(--ls-ink-secondary)] sm:text-base">
                Report civic issues in your neighborhood and follow transparent, evidence-backed
                progress toward accountable public services.
              </p>
              <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
                <a
                  href={buildLoginUrlWithReturn('/portal/report')}
                  className="inline-flex min-h-12 items-center gap-2 rounded-full bg-[var(--ls-brand)] px-7 py-3 text-sm font-semibold text-[var(--ls-on-brand)] shadow-sm transition hover:-translate-y-0.5 hover:bg-[var(--ls-brand-hover)]"
                >
                  <span>Report an Issue</span>
                  <span aria-hidden="true">→</span>
                </a>
                <a
                  href="/services"
                  className="inline-flex min-h-12 items-center gap-2 rounded-full border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-7 py-3 text-sm font-semibold text-[var(--ls-ink)] transition hover:-translate-y-0.5 hover:border-[var(--ls-brand)] hover:bg-[var(--ls-hover)]"
                >
                  <span>Explore Services</span>
                </a>
              </div>
            </div>
          </div>
        </section>
      </div>
    </PublicLayout>
  )
}
