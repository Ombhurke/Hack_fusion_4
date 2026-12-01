import React, { useMemo, useState } from 'react'
import { EmergencyCallButton } from '../../components/EmergencyCallButton'
import { NandedSkylineArtwork } from '../../components/NandedSkylineArtwork'
import { PublicLayout } from '../../layouts/PublicLayout'

interface ServiceDirectoryEntry {
  slug: string
  categoryName: string
  departmentName: string
  summary: string
  slaDays: number
  examples: string[]
}

const SERVICE_CATALOG: ServiceDirectoryEntry[] = [
  {
    slug: 'water-supply',
    categoryName: 'Water supply',
    departmentName: 'Water Supply & Sanitation',
    summary: 'No supply, pipeline leakage, contamination, and low water pressure.',
    slaDays: 3,
    examples: ['No water supply in ward', 'Burst main pipe', 'Contaminated tap water'],
  },
  {
    slug: 'roads-transport',
    categoryName: 'Roads & transport',
    departmentName: 'Public Works Department',
    summary: 'Potholes, damaged road surfaces, footpath hazards, and blocked culverts.',
    slaDays: 7,
    examples: ['Deep potholes on main road', 'Broken pedestrian footpath', 'Damaged speed breaker'],
  },
  {
    slug: 'sanitation',
    categoryName: 'Sanitation',
    departmentName: 'Solid Waste & Sanitation',
    summary: 'Uncollected garbage, overflowing bins, and blocked surface drains.',
    slaDays: 2,
    examples: ['Missed waste collection', 'Blocked storm drain', 'Overflowing community bin'],
  },
  {
    slug: 'street-lighting',
    categoryName: 'Street lighting',
    departmentName: 'Electrical & Street Lighting',
    summary: 'Non-working street lights, flickering poles, and exposed junction boxes.',
    slaDays: 3,
    examples: ['Dark street segment', 'Broken pole fixture', 'Timer malfunction'],
  },
  {
    slug: 'environment',
    categoryName: 'Environment',
    departmentName: 'Environment & Parks',
    summary: 'Open waste burning, noise pollution, and public park maintenance.',
    slaDays: 5,
    examples: ['Illegal waste burning', 'Fallen tree hazard', 'Park upkeep issue'],
  },
  {
    slug: 'animal-husbandry',
    categoryName: 'Animal husbandry & stray care',
    departmentName: 'Animal Husbandry Department',
    summary: 'Stray animal care, veterinary support, and livestock health concerns.',
    slaDays: 5,
    examples: ['Injured stray animal', 'Veterinary camp request'],
  },
]

export const ServicesDirectoryPage: React.FC<{ slug?: string }> = ({ slug }) => {
  const [search, setSearch] = useState('')

  const selectedService = useMemo(
    () => (slug ? SERVICE_CATALOG.find((s) => s.slug === slug) ?? null : null),
    [slug],
  )

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    if (!q) return SERVICE_CATALOG
    return SERVICE_CATALOG.filter(
      (item) =>
        item.categoryName.toLowerCase().includes(q) ||
        item.departmentName.toLowerCase().includes(q) ||
        item.summary.toLowerCase().includes(q),
    )
  }, [search])

  if (selectedService) {
    return (
      <PublicLayout activePath="/services" showFooterArtwork={true}>
        <div className="mx-auto max-w-4xl px-4 py-8 sm:px-6 lg:px-8 space-y-6">
          <a
            href="/services"
            className="inline-flex items-center text-sm font-semibold text-[var(--ls-brand-800)] underline underline-offset-4 hover:text-[var(--ls-brand-700)]"
          >
            &larr; All services
          </a>

          <section className="rounded-lg border border-[var(--ls-border-strong)]/45 bg-[var(--ls-surface)] p-6 sm:p-8 space-y-6">
            <div className="flex flex-wrap items-start justify-between gap-4 border-b border-[var(--ls-border)] pb-5">
              <div className="flex items-start gap-4">
                <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-md bg-[var(--ls-brand-800)] text-white">
                  <svg viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
                    <path d="M4 7h16M4 12h16M4 17h10" strokeLinecap="round" />
                  </svg>
                </div>
                <div>
                  <h1 className="ls-serif text-3xl font-bold text-[var(--ls-ink)]">
                    {selectedService.categoryName}
                  </h1>
                  <div className="mt-2 flex flex-wrap items-center gap-3 text-xs">
                    <span className="text-[var(--ls-muted)]">
                      <strong className="text-[var(--ls-ink)]">Department:</strong>{' '}
                      {selectedService.departmentName}
                    </span>
                    <span className="rounded-full border border-[var(--ls-brand-800)]/30 bg-[var(--ls-brand-100)] px-3 py-0.5 font-semibold text-[var(--ls-brand-800)]">
                      SLA: {selectedService.slaDays} working days
                    </span>
                  </div>
                </div>
              </div>
            </div>

            <p className="text-sm leading-relaxed text-[var(--ls-ink)]">{selectedService.summary}</p>

            <div className="border-t border-[var(--ls-border)] pt-5">
              <h2 className="ls-serif text-lg font-bold text-[var(--ls-ink)]">Example issues</h2>
              <ul className="mt-2.5 list-disc space-y-1.5 pl-5 text-sm text-[var(--ls-muted)]">
                {selectedService.examples.map((ex) => (
                  <li key={ex}>{ex}</li>
                ))}
              </ul>
            </div>

            <div className="flex flex-wrap items-center gap-3 border-t border-[var(--ls-border)] pt-5">
              <a
                href="/login"
                className="rounded-md bg-[var(--ls-brand-800)] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
              >
                &rarr; Start this grievance
              </a>
              <a
                href="/track"
                className="rounded-md px-3 py-2 text-sm font-semibold text-[var(--ls-ink)] underline underline-offset-4 hover:text-[var(--ls-brand-800)]"
              >
                Track existing request
              </a>
              <EmergencyCallButton variant="outline" />
            </div>
          </section>
        </div>
      </PublicLayout>
    )
  }

  return (
    <PublicLayout activePath="/services">
      <div className="mx-auto max-w-[1360px] px-4 py-8 sm:px-6 lg:px-8 space-y-6">
        <div className="space-y-3 border-b border-[var(--ls-border-strong)] pb-5">
          <a
            href="/"
            className="inline-flex items-center text-xs font-semibold text-[var(--ls-brand-800)] underline underline-offset-4"
          >
            &larr; Back to home
          </a>
          <h1 className="ls-serif text-3xl font-bold tracking-tight text-[var(--ls-ink)] sm:text-4xl">
            Services &amp; Departments
          </h1>
          <p className="max-w-2xl text-sm text-[var(--ls-muted)]">
            Browse all civic services offered by Nanded Municipal Corporation, with service details,
            responsible departments and expected resolution time (SLA).
          </p>
        </div>

        <div className="w-full">
          <label htmlFor="service-search" className="sr-only">
            Search service categories
          </label>
          <input
            id="service-search"
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search service categories..."
            className="w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-4 py-2.5 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
          />
        </div>

        {filtered.length === 0 ? (
          <div className="rounded-lg border border-dashed border-[var(--ls-border)] bg-[var(--ls-surface)] p-8 text-center text-sm text-[var(--ls-muted)]">
            No matching service categories found.
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
            {filtered.map((svc) => (
              <a
                key={svc.slug}
                href={`/services/${svc.slug}`}
                className="group flex flex-col justify-between rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 transition-colors hover:border-[var(--ls-brand-800)]"
              >
                <div className="space-y-3">
                  <h2 className="ls-serif text-lg font-bold text-[var(--ls-ink)] group-hover:text-[var(--ls-brand-800)]">
                    {svc.categoryName}
                  </h2>
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="rounded-full border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] px-2.5 py-0.5 font-medium text-[var(--ls-ink)]">
                      {svc.departmentName}
                    </span>
                    <span className="rounded-full border border-[var(--ls-brand-800)]/30 bg-[var(--ls-brand-100)] px-2.5 py-0.5 font-semibold text-[var(--ls-brand-800)]">
                      SLA: {svc.slaDays} days
                    </span>
                  </div>
                  <p className="text-sm leading-relaxed text-[var(--ls-muted)]">{svc.summary}</p>
                </div>
                <span className="mt-4 inline-flex items-center text-xs font-semibold text-[var(--ls-brand-800)] underline underline-offset-4">
                  View details &rarr;
                </span>
              </a>
            ))}
          </div>
        )}

        <div className="pt-4">
          <NandedSkylineArtwork />
        </div>
      </div>
    </PublicLayout>
  )
}
