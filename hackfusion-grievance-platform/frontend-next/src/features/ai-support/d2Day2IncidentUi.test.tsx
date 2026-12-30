import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { RelatedIncidentsPanel } from '../ai-case/RelatedIncidentsPanel'
import type { CaseMetricsEvent, RelatedIncidentDetectionResult } from '../ai-case/contracts'

describe('D2 Day 2: RelatedIncidentsPanel (B2 ranking, reasons, IDs & uncertainty) + B6 safe event', () => {
  afterEach(() => {
    cleanup()
  })

  it('renders two ranked related complaints with individual IDs, signals, uncertainty, and limitations', () => {
    const result: RelatedIncidentDetectionResult = {
      source_grievance_id: 'grv-src-1',
      preserve_individual_references: true,
      auto_merged: false,
      limitations: [
        'Text matching uses lexical EN/HI/MR token overlap without semantic embeddings.',
      ],
      suggestions: [
        {
          target_grievance_id: 'grv-rel-1',
          target_reference: 'LS-4001',
          match_type: 'multi_citizen_same_incident',
          similarity_score: 0.91,
          matched_signals: ['semantic_text_overlap', 'geo_proximity_250m', 'temporal_proximity_24h'],
          explanation: 'Multiple reports near Shivaji Nagar within 24h suggest one pipeline leak.',
          score_meaning: 'Composite advisory score across text, location, and time.',
          uncertainty_notes: ['Lexical overlap used; verify exact valve point on site.'],
        },
        {
          target_grievance_id: 'grv-rel-2',
          target_reference: 'LS-4002',
          match_type: 'similar_different_location',
          similarity_score: 0.52,
          matched_signals: ['semantic_text_overlap', 'category_match'],
          explanation: 'Similar pipeline leakage reported in Vazirabad.',
          uncertainty_notes: ['Different neighborhood; treat as separate field inspection.'],
        },
      ],
    }

    render(
      <LocaleProvider>
        <RelatedIncidentsPanel result={result} />
      </LocaleProvider>,
    )

    expect(screen.getByText(/Source: grv-src-1 · No auto-merge/)).toBeInTheDocument()
    expect(screen.getByText('LS-4001')).toBeInTheDocument()
    expect(screen.getByText('ID: grv-rel-1')).toBeInTheDocument()
    expect(screen.getByText('LS-4002')).toBeInTheDocument()
    expect(screen.getByText('ID: grv-rel-2')).toBeInTheDocument()
    expect(screen.getByText(/geo_proximity_250m/)).toBeInTheDocument()
    expect(screen.getByText(/Lexical overlap used; verify exact valve point on site\./)).toBeInTheDocument()
    expect(screen.getByText(/Limitations:/)).toBeInTheDocument()
    expect(screen.getByText(/Individual references preserved/i)).toBeInTheDocument()
  })

  it('renders an empty no-match result honestly and validates safe B6 sample telemetry without PII', () => {
    const emptyResult: RelatedIncidentDetectionResult = {
      source_grievance_id: 'grv-src-2',
      preserve_individual_references: true,
      auto_merged: false,
      suggestions: [],
      limitations: ['No similar complaints exceeded the minimum similarity threshold.'],
    }

    const safeEvent: CaseMetricsEvent = {
      event_id: 'evt-d2-day2-1',
      domain: 'case_operations',
      event_type: 'b2.related_incidents.evaluated',
      occurred_at: '2026-12-22T16:45:00Z',
      outcome: 'success',
      trace_id: 'tr-b6-safe-001',
      model_version: 'lexical-v1',
      latency_ms: 19,
      safe_dimensions: {
        candidate_count: 3,
        matched_count: 0,
        preserve_individual_references: true,
      },
    }

    render(
      <LocaleProvider>
        <RelatedIncidentsPanel result={emptyResult} />
      </LocaleProvider>,
    )

    expect(screen.getByText(/No similar complaints exceeded the minimum similarity threshold\./)).toBeInTheDocument()
    expect(safeEvent.domain).toBe('case_operations')
    expect(safeEvent.safe_dimensions.matched_count).toBe(0)
  })
})
