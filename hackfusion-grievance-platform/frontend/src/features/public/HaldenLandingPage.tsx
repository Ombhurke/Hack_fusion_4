import React, { useEffect, useState } from 'react'
import { CivicEcosystem3D } from '../../components/CivicEcosystem3D'
import { PublicLayout } from '../../layouts/PublicLayout'
import { buildLoginUrlWithReturn } from '../../routes/routeRegistry'
import { navigateSpa } from '../ai-support/tourEngine'
import { SERVICE_CATALOG } from './serviceCatalog'
import { ServiceCategoryIcon } from './ServicesDirectoryPage'
import './LandingMotion.css'

const SERVICE_DESCRIPTIONS: Record<string, string> = {
  'water-supply': 'Pipeline leakage, irregular supply, low pressure, and water quality concerns.',
  'roads-transport': 'Potholes, damaged road surfaces, waterlogging, and traffic infrastructure.',
  sanitation: 'Garbage collection, open dumping, overflowing bins, and street cleanliness.',
  'street-lighting': 'Non-working streetlights, dark stretches, and exposed electrical hazards.',
  environment: 'Fallen trees, park upkeep, drainage overflow, and local pollution.',
  'animal-welfare': 'Stray animal hazards, rescue assistance, and public safety support.',
}

const ECOSYSTEM_NODES = [
  {
    code: '01',
    title: 'AI-Assisted Understanding',
    desc: 'Sahayak guides citizens step-by-step in English, Hindi, or Marathi and drafts structured complaints.',
  },
  {
    code: '02',
    title: 'Intelligent Routing',
    desc: 'Category Master rules map each grievance to the responsible department and jurisdiction.',
  },
  {
    code: '03',
    title: 'Officer & Field Coordination',
    desc: 'Authorized officers review, prioritize, assign work orders, and oversee field resolution.',
  },
  {
    code: '04',
    title: 'Multi-Channel Updates',
    desc: 'Keep citizens informed inside the portal with real status timelines and department messaging.',
  },
  {
    code: '05',
    title: 'Evidence-Based Verification',
    desc: 'Resolution proof and officer verification accompany closure, with citizen feedback & dispute rights.',
  },
]

const TRUST_PILLARS = [
  {
    title: 'Transparent tracking',
    desc: 'Every grievance receives a unique tracking reference and chronological activity timeline.',
  },
  {
    title: 'Accountable coordination',
    desc: 'Clear department ownership and officer oversight from intake through completion.',
  },
  {
    title: 'Evidence-based closure',
    desc: 'Uploaded proof and receipts remain attached so outcomes can be reviewed clearly.',
  },
  {
    title: 'Citizen notifications',
    desc: 'Direct department message threads and status updates keep citizens informed.',
  },
  {
    title: 'Human-supervised decisions',
    desc: 'Intelligence is not Authority — AI assists and recommends while humans govern restricted actions.',
  },
]

export const HaldenLandingPage: React.FC = () => {
  const [quickRef, setQuickRef] = useState('')
  const [trackError, setTrackError] = useState<string | null>(null)

  // Lightweight scroll-reveal observer with clean unmount
  useEffect(() => {
    if (typeof window === 'undefined') return
    const els = Array.from(document.querySelectorAll<HTMLElement>('.ls-reveal'))
    if (els.length === 0) return

    const reduced =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    if (reduced || typeof IntersectionObserver === 'undefined') {
      for (const el of els) el.dataset.visible = 'true'
      return
    }

    const obs = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            ;(entry.target as HTMLElement).dataset.visible = 'true'
            obs.unobserve(entry.target)
          }
        }
      },
      { threshold: 0.14, rootMargin: '0px 0px -32px 0px' },
    )
    for (const el of els) obs.observe(el)
    return () => obs.disconnect()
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

  const marqueeItems = [...SERVICE_CATALOG, ...SERVICE_CATALOG]

  return (
    <PublicLayout activePath="/">
      {/* B. Hero Section */}
      <section className="relative overflow-hidden border-b border-[var(--ls-divider)]">
        <div className="ls-grid-bg pointer-events-none absolute inset-0 opacity-45" aria-hidden="true" />
        <div className="relative mx-auto w-full max-w-[1440px] px-4 py-12 sm:px-6 sm:py-16 lg:px-8 lg:py-20">
          <div className="grid grid-cols-1 items-center gap-10 lg:grid-cols-12 lg:gap-12">
            <div className="space-y-5 lg:col-span-7">
              <p className="ls-hero-stagger inline-flex items-center gap-2 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-1 text-[11px] font-semibold uppercase tracking-widest text-[var(--ls-brand)] shadow-2xs">
                <span className="h-1.5 w-1.5 rounded-full bg-[var(--ls-brand)]" />
                <span>Civic Grievance Intelligence</span>
              </p>

              <h1 className="ls-serif ls-hero-stagger ls-hero-delay-1 text-4xl font-semibold tracking-tight text-[var(--ls-ink)] sm:text-5xl sm:leading-[1.08] lg:text-[56px]">
                Your Concerns Deserve Action.
              </h1>

              <p className="ls-hero-stagger ls-hero-delay-2 max-w-xl text-base leading-relaxed text-[var(--ls-ink-secondary)]">
                LokSuno connects citizens directly with responsible municipal departments, streamlines
                multilingual grievance filing with Sahayak, and tracks every issue transparently
                until verified resolution.
              </p>

              <div className="ls-hero-stagger ls-hero-delay-3 flex flex-wrap items-center gap-3 pt-1">
                <a
                  href={buildLoginUrlWithReturn('/portal/report')}
                  className="inline-flex min-h-11 items-center gap-2 rounded-full bg-[var(--ls-brand)] px-6 py-2.5 text-sm font-semibold text-[var(--ls-on-brand)] shadow-sm transition-all hover:bg-[var(--ls-brand-hover)] hover:shadow"
                >
                  <span>Report an Issue</span>
                  <span aria-hidden="true">→</span>
                </a>
                <button
                  type="button"
                  onClick={handleOpenGuestSahayak}
                  className="inline-flex min-h-11 items-center gap-2 rounded-full border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-6 py-2.5 text-sm font-semibold text-[var(--ls-ink)] transition-colors hover:border-[var(--ls-brand)] hover:bg-[var(--ls-hover)]"
                >
                  <svg
                    viewBox="0 0 20 20"
                    className="h-4 w-4 text-[var(--ls-brand)]"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth={1.7}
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
            </div>

            <div className="ls-hero-stagger ls-hero-delay-4 lg:col-span-5">
              <CivicEcosystem3D />
            </div>
          </div>
        </div>
      </section>

      {/* C. Live Grievance Tracking Card */}
      <section className="mx-auto w-full max-w-[1440px] px-4 py-8 sm:px-6 lg:px-8">
        <div className="ls-reveal rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 shadow-xs sm:p-6">
          <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex items-start gap-3">
              <span className="mt-0.5 inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] text-[var(--ls-brand)]">
                <svg viewBox="0 0 20 20" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={1.7} aria-hidden="true">
                  <circle cx="9" cy="9" r="5.5" />
                  <path d="M13.5 13.5 17 17" strokeLinecap="round" />
                </svg>
              </span>
              <div>
                <h2 className="text-base font-semibold text-[var(--ls-ink)]">
                  Track your grievance
                </h2>
                <p className="text-xs text-[var(--ls-muted)] sm:text-sm">
                  Enter your LokSuno reference ID to view real-time status and history.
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

      {/* Subtle Horizontal Civic-Service Marquee */}
      <div className="ls-marquee-wrap overflow-hidden border-y border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]/65 py-2.5">
        <div className="ls-marquee-track flex items-center gap-8 text-xs font-medium text-[var(--ls-ink-secondary)]">
          {marqueeItems.map((svc, idx) => (
            <span key={`${svc.slug}-${idx}`} className="inline-flex shrink-0 items-center gap-2">
              <span className="h-1.5 w-1.5 rounded-full bg-[var(--ls-brand)]/70" />
              <span>{svc.categoryName}</span>
            </span>
          ))}
        </div>
      </div>

      {/* D. Civic Services Showcase */}
      <section className="mx-auto w-full max-w-[1440px] space-y-6 px-4 py-14 sm:px-6 lg:px-8">
        <div className="ls-reveal flex flex-wrap items-end justify-between gap-3">
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-widest text-[var(--ls-brand)]">
              Service Directory
            </p>
            <h2 className="ls-serif mt-1 text-2xl font-semibold text-[var(--ls-ink)] sm:text-3xl">
              Browse civic services
            </h2>
            <p className="mt-1 max-w-xl text-xs text-[var(--ls-muted)] sm:text-sm">
              Reference category guide. Authoritative department routing and SLA targets are
              confirmed after sign-in.
            </p>
          </div>
          <a
            href="/services"
            className="text-sm font-semibold text-[var(--ls-brand)] hover:underline"
          >
            View all services →
          </a>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {SERVICE_CATALOG.map((svc) => (
            <a
              key={svc.slug}
              href={`/services/${svc.slug}`}
              className="ls-service-card ls-reveal group flex flex-col justify-between rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5"
            >
              <div>
                <span className="inline-flex h-10 w-10 items-center justify-center rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] text-[var(--ls-brand)] transition-colors group-hover:bg-[var(--ls-brand)] group-hover:text-[var(--ls-on-brand)]">
                  <ServiceCategoryIcon slug={svc.slug} />
                </span>
                <h3 className="mt-3.5 text-base font-semibold text-[var(--ls-ink)] group-hover:text-[var(--ls-brand)]">
                  {svc.categoryName}
                </h3>
                <p className="mt-1 text-xs leading-relaxed text-[var(--ls-muted)]">
                  {SERVICE_DESCRIPTIONS[svc.slug] ||
                    'Submit and track issues under this municipal service category.'}
                </p>
              </div>
              <span className="mt-4 inline-flex items-center gap-1 text-xs font-semibold text-[var(--ls-brand)]">
                <span>Explore category</span>
                <span aria-hidden="true" className="transition-transform group-hover:translate-x-1">
                  →
                </span>
              </span>
            </a>
          ))}
        </div>
      </section>

      {/* E. How LokSuno Works */}
      <section
        id="how-it-works"
        className="border-y border-[var(--ls-divider)] bg-[var(--ls-surface)] py-14"
      >
        <div className="mx-auto w-full max-w-[1440px] space-y-8 px-4 sm:px-6 lg:px-8">
          <div className="ls-reveal max-w-xl">
            <p className="text-[11px] font-semibold uppercase tracking-widest text-[var(--ls-brand)]">
              How It Works
            </p>
            <h2 className="ls-serif mt-1 text-2xl font-semibold text-[var(--ls-ink)] sm:text-3xl">
              Three steps from report to resolution
            </h2>
          </div>

          <div className="relative grid grid-cols-1 gap-8 md:grid-cols-3">
            {/* Desktop horizontal connector */}
            <div
              aria-hidden="true"
              className="pointer-events-none absolute left-10 right-10 top-6 hidden h-px bg-[var(--ls-divider)] md:block"
            />
            {[
              {
                step: '01',
                title: 'Report Your Issue',
                desc: 'Describe the issue through Sahayak or the structured grievance form in English, Hindi, or Marathi.',
              },
              {
                step: '02',
                title: 'Intelligent Department Review',
                desc: 'The platform analyzes and routes the grievance to the responsible department with officer oversight.',
              },
              {
                step: '03',
                title: 'Track the Resolution',
                desc: 'Follow progress on a transparent timeline, review resolution evidence, and verify the outcome.',
              },
            ].map((item) => (
              <div key={item.step} className="ls-reveal relative flex gap-4 md:flex-col md:gap-3">
                <span className="relative z-10 inline-flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] font-mono text-sm font-bold text-[var(--ls-brand)] shadow-2xs">
                  {item.step}
                </span>
                <div className="space-y-1">
                  <h3 className="text-base font-semibold text-[var(--ls-ink)]">{item.title}</h3>
                  <p className="text-sm leading-relaxed text-[var(--ls-muted)]">{item.desc}</p>
                </div>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* F. Intelligent Civic Ecosystem */}
      <section className="mx-auto w-full max-w-[1440px] space-y-6 px-4 py-14 sm:px-6 lg:px-8">
        <div className="ls-reveal max-w-2xl">
          <p className="text-[11px] font-semibold uppercase tracking-widest text-[var(--ls-brand)]">
            Connected Architecture
          </p>
          <h2 className="ls-serif mt-1 text-2xl font-semibold text-[var(--ls-ink)] sm:text-3xl">
            Intelligent Civic Ecosystem
          </h2>
          <p className="mt-1.5 text-sm leading-relaxed text-[var(--ls-ink-secondary)]">
            LokSuno combines AI-assisted intake, deterministic policy routing, and human-supervised
            verification across one accountable workflow.
          </p>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {ECOSYSTEM_NODES.map((node) => (
            <div
              key={node.code}
              className="ls-reveal flex flex-col rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 shadow-2xs"
            >
              <span className="font-mono text-xs font-bold text-[var(--ls-brand)]">{node.code}</span>
              <h3 className="mt-2 text-sm font-semibold text-[var(--ls-ink)]">{node.title}</h3>
              <p className="mt-1.5 text-xs leading-relaxed text-[var(--ls-muted)]">{node.desc}</p>
            </div>
          ))}
        </div>
      </section>

      {/* G. Citizen Trust Section */}
      <section className="border-y border-[var(--ls-divider)] bg-[var(--ls-surface)] py-14">
        <div className="mx-auto w-full max-w-[1440px] px-4 sm:px-6 lg:px-8">
          <div className="grid grid-cols-1 gap-8 lg:grid-cols-12">
            <div className="ls-reveal space-y-3 lg:col-span-5">
              <p className="text-[11px] font-semibold uppercase tracking-widest text-[var(--ls-brand)]">
                Trust & Governance
              </p>
              <h2 className="ls-serif text-2xl font-semibold text-[var(--ls-ink)] sm:text-3xl">
                Intelligence is not Authority.
              </h2>
              <p className="text-sm leading-relaxed text-[var(--ls-ink-secondary)]">
                Technology helps classify, organize, and surface critical civic issues faster —
                while authorized officers remain accountable for every restricted action, sensitive
                grievance, and final resolution decision.
              </p>
            </div>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:col-span-7">
              {TRUST_PILLARS.map((pillar) => (
                <div
                  key={pillar.title}
                  className="ls-reveal rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-4"
                >
                  <h3 className="text-sm font-semibold text-[var(--ls-ink)]">{pillar.title}</h3>
                  <p className="mt-1 text-xs leading-relaxed text-[var(--ls-muted)]">
                    {pillar.desc}
                  </p>
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>

      {/* H. Final CTA */}
      <section className="mx-auto w-full max-w-[1440px] px-4 py-14 sm:px-6 lg:px-8">
        <div className="ls-reveal rounded-3xl border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-6 py-12 text-center sm:px-12">
          <h2 className="ls-serif mx-auto max-w-2xl text-3xl font-semibold tracking-tight text-[var(--ls-ink)] sm:text-4xl">
            Better Cities Begin With Voices Being Heard.
          </h2>
          <p className="mx-auto mt-3 max-w-xl text-sm leading-relaxed text-[var(--ls-ink-secondary)]">
            Report civic issues in your neighborhood and follow real progress toward cleaner, safer,
            more accountable public services.
          </p>
          <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
            <a
              href={buildLoginUrlWithReturn('/portal/report')}
              className="inline-flex min-h-11 items-center gap-2 rounded-full bg-[var(--ls-brand)] px-6 py-2.5 text-sm font-semibold text-[var(--ls-on-brand)] shadow-sm transition hover:bg-[var(--ls-brand-hover)]"
            >
              <span>Report an Issue</span>
              <span aria-hidden="true">→</span>
            </a>
            <a
              href="/services"
              className="inline-flex min-h-11 items-center gap-2 rounded-full border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-6 py-2.5 text-sm font-semibold text-[var(--ls-ink)] transition hover:border-[var(--ls-brand)] hover:bg-[var(--ls-hover)]"
            >
              <span>Explore Services</span>
            </a>
          </div>
        </div>
      </section>
    </PublicLayout>
  )
}
