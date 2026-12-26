import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { CitizenConsultationCard } from '../v4-consultation'
import { V4RolePortalsWorkspace } from './V4RolePortalsWorkspace'

describe('B09 V4RolePortalsWorkspace across all four roles and locales', () => {
  afterEach(() => {
    cleanup()
  })

  it('switches cleanly across citizen, officer, supervisor, and admin portals', () => {
    render(<V4RolePortalsWorkspace initialRole="citizen" />)
    expect(screen.getByText('Repair reported • please verify')).toBeTruthy()
    expect(screen.getByText(/Simulation \/ integration preview/i)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'officer' }))
    expect(screen.getByText(/Decision Packet pkt-sim-1/)).toBeTruthy()
    expect(screen.getByText(/Mail connector disabled/)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'supervisor' }))
    expect(screen.getByText('4/5')).toBeTruthy()
    expect(screen.getByText(/No eligible non-conflicted independent reviewer/i)).toBeTruthy()
    expect(screen.getByText(/Prior official status preserved/i)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'admin' }))
    expect(screen.getByText('Employee policy studio')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Publish revision' }).hasAttribute('disabled')).toBe(
      true,
    )
  })

  it('renders citizen consultation card in English, Hindi, and Marathi', () => {
    const { rerender } = render(
      <CitizenConsultationCard
        trackingRef="LS-SIM-1"
        cycleId="cyc-1"
        evidenceVersion={1}
        locale="en"
        officialSlaDueIso="2026-12-28T18:00:00+05:30"
        acknowledgementDueIso="2026-12-26T09:00:00+05:30"
        committedCompletionIso="2026-12-27T18:00:00+05:30"
        citizenDueIso="2027-01-01T09:00:00+05:30"
      />,
    )
    expect(screen.getByText('Repair reported • please verify')).toBeTruthy()

    rerender(
      <CitizenConsultationCard
        trackingRef="LS-SIM-1"
        cycleId="cyc-1"
        evidenceVersion={1}
        locale="hi"
        officialSlaDueIso="2026-12-28T18:00:00+05:30"
        acknowledgementDueIso="2026-12-26T09:00:00+05:30"
        committedCompletionIso="2026-12-27T18:00:00+05:30"
        citizenDueIso="2027-01-01T09:00:00+05:30"
      />,
    )
    expect(screen.getByText('मरम्मत की सूचना दी गई • कृपया पुष्टि करें')).toBeTruthy()

    rerender(
      <CitizenConsultationCard
        trackingRef="LS-SIM-1"
        cycleId="cyc-1"
        evidenceVersion={1}
        locale="mr"
        officialSlaDueIso="2026-12-28T18:00:00+05:30"
        acknowledgementDueIso="2026-12-26T09:00:00+05:30"
        committedCompletionIso="2026-12-27T18:00:00+05:30"
        citizenDueIso="2027-01-01T09:00:00+05:30"
      />,
    )
    expect(screen.getByText('दुरुस्ती नोंदवली • कृपया पडताळणी करा')).toBeTruthy()
  })
})
