import React, { useMemo, useState } from 'react'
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
      <PublicLayout activePath="/services">
        <div className="mx-auto max-w-4xl px-4 py-8 sm:px-6 lg:px-8 space-y-6">
          <a
            href="/services"
            className="inline-flex items-center text-sm font-medium text-[var(--ls-brand-700)] hover:underline"
          >
            &larr; Back to service directory
          </a>

          <section className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:p-8 space-y-5">
            <div className="flex flex-wrap items-start justify-between gap-4 border-b border-[var(--ls-border)] pb-5">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wider text-[var(--ls-brand-700)]">
                  {selectedService.departmentName}
                </p>
                <h1 className="mt-1 text-2xl font-bold text-[var(--ls-ink)]">
                  {selectedService.categoryName}
                </h1>
                <p className="mt-2 text-sm text-[var(--ls-muted)]">{selectedService.summary}</p>
              </div>
              <span className="rounded-full bg-[var(--ls-brand-50)] border border-[var(--ls-border)] px-3 py-1 text-xs font-semibold text-[var(--ls-brand-800)]">
                Target SLA: {selectedService.slaDays} working days
              </span>
            </div>

            <div>
              <h2 className="text-sm font-semibold text-[var(--ls-ink)]">Common issues covered</h2>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-[var(--ls-muted)]">
                {selectedService.examples.map((ex) => (
                  <li key={ex}>{ex}</li>
                ))}
              </ul>
            </div>

            <div className="flex flex-wrap gap-3 pt-2">
              <a
                href="/login"
                className="rounded-lg bg-[var(--ls-brand-800)] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
              >
                Start this grievance
              </a>
              <a
                href="/track"
                className="rounded-lg border border-[var(--ls-border)] bg-white px-4 py-2.5 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
              >
                Track existing request
              </a>
            </div>
          </section>
        </div>
      </PublicLayout>
    )
  }

  return (
    <PublicLayout activePath="/services">
      <div className="mx-auto max-w-[1360px] px-4 py-8 sm:px-6 lg:px-8 space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wider text-[var(--ls-brand-700)]">
              Public Service Directory
            </p>
            <h1 className="mt-1 text-2xl font-bold text-[var(--ls-ink)]">
              Services &amp; Departments
            </h1>
            <p className="mt-1 text-sm text-[var(--ls-muted)]">
              Choose a service area to review SLA targets and report an issue.
            </p>
          </div>
          <div className="w-full sm:w-80">
            <label htmlFor="service-search" className="sr-only">
              Search services
            </label>
            <input
              id="service-search"
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search services or departments..."
              className="w-full rounded-lg border border-[var(--ls-border)] bg-white px-3.5 py-2 text-sm text-[var(--ls-ink)]"
            />
          </div>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {filtered.map((item) => (
            <article
              key={item.slug}
              className="flex flex-col justify-between rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 shadow-xs"
            >
              <div>
                <p className="text-xs font-medium text-[var(--ls-brand-700)]">
                  {item.departmentName}
                </p>
                <h2 className="mt-1 text-base font-bold text-[var(--ls-ink)]">
                  {item.categoryName}
                </h2>
                <p className="mt-1.5 text-sm text-[var(--ls-muted)]">{item.summary}</p>
              </div>
              <div className="mt-4 flex items-center justify-between border-t border-[var(--ls-border)] pt-3">
                <span className="text-xs font-medium text-[var(--ls-muted)]">
                  SLA: {item.slaDays} days
                </span>
                <a
                  href={`/services/${item.slug}`}
                  className="text-xs font-semibold text-[var(--ls-brand-700)] hover:underline"
                >
                  View service &rarr;
                </a>
              </div>
            </article>
          ))}
        </div>
      </div>
    </PublicLayout>
  )
}
