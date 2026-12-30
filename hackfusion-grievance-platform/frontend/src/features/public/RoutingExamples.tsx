import { useState } from 'react'
import { buildLoginUrlWithReturn } from '../../routes/routeRegistry'

const examples = [
  {
    issue: 'Irregular water supply in Nanded',
    category: 'water-supply',
    department: 'Water Supply Department',
    review: false,
    detail: 'The agent can request an inspection and follow up for a verified note. You can track the response with your grievance reference.',
  },
  {
    issue: 'Missed waste collection in Nanded',
    category: 'sanitation',
    department: 'Municipal Administration',
    review: false,
    detail: 'The local rule routes this report to Municipal Administration. The agent can request collection and ask for before and after photos.',
  },
  {
    issue: 'Streetlight outage in Degloor',
    category: 'street-lighting',
    department: 'Electricity Distribution Department',
    review: true,
    detail: 'Degloor requires an officer to review this category before work can be dispatched.',
  },
  {
    issue: 'Water quality concern in Nanded',
    category: 'water-supply',
    department: 'Water Supply Department',
    review: true,
    detail: 'This is a sensitive report. An authorized officer reviews it and the reporter’s identity is protected.',
  },
]

export function RoutingExamples() {
  const [index, setIndex] = useState(0)
  const item = examples[index]
  return (
    <section aria-labelledby="routing-heading" className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5">
      <h2 id="routing-heading" className="text-lg font-semibold">How would my report be handled?</h2>
      <p className="mt-1 text-sm text-[var(--ls-muted)]">
        Explore an example from HackFusion 4. Selecting one does not file a report.
      </p>
      <div className="mt-4 grid gap-5 md:grid-cols-2">
        <div>
          <label htmlFor="example-case" className="text-sm font-medium">Example grievance</label>
          <select id="example-case" value={index} onChange={e => setIndex(Number(e.target.value))}
            className="mt-2 w-full rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] p-3 text-sm">
            {examples.map((entry, i) => <option key={entry.issue} value={i}>{entry.issue}</option>)}
          </select>
          <a className="mt-4 inline-block text-sm font-semibold text-[var(--ls-brand)] underline"
            href={buildLoginUrlWithReturn('/portal/report?category=' + item.category)}>
            Sign in to report a similar issue
          </a>
        </div>
        <div aria-live="polite" className="space-y-2 text-sm">
          <h3 className="font-semibold text-[var(--ls-brand)]">
            {item.review ? 'Officer review required' : 'Eligible for dispatch without prior officer approval'}
          </h3>
          <p className="font-medium">{item.department}</p>
          <p>{item.detail}</p>
          {!item.review && <p className="text-[var(--ls-muted)]">
            If no verified team or delivery channel is available, an officer takes over. Dispatch does not close the case.
          </p>}
        </div>
      </div>
    </section>
  )
}
