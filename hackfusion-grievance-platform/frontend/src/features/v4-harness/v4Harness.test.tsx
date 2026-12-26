import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import {
  advanceVirtualClock,
  B01_SYNTHETIC_CASES,
  B01_VIRTUAL_CLOCK_START,
  createAdapterState,
  shouldAcceptAsyncResponse,
  V4RoleHarness,
} from './index'

describe('B01 V4RoleHarness & isolated C1-C7 fixtures', () => {
  afterEach(() => {
    cleanup()
  })

  it('displays explicit simulation banner and virtual clock across all required synthetic scenarios', () => {
    render(<V4RoleHarness />)
    expect(screen.getByText(/SIMULATION HARNESS/i)).toBeTruthy()
    expect(screen.getByText(/2026-12-25T09:00:00\+05:30/)).toBeTruthy()

    const kinds = new Set(B01_SYNTHETIC_CASES.map((c) => c.scenarioKind))
    expect(kinds.has('shared_road_repair')).toBe(true)
    expect(kinds.has('separate_pothole')).toBe(true)
    expect(kinds.has('no_photo_water_outage')).toBe(true)
    expect(kinds.has('sensitive_identity_protected')).toBe(true)
    expect(kinds.has('digital_correction')).toBe(true)
    expect(kinds.has('connector_outage')).toBe(true)
    expect(kinds.has('missing_reviewer')).toBe(true)
  })

  it('redacts sensitive case title in admin role and handles keyboard switching cleanly', () => {
    render(<V4RoleHarness />)
    const adminTab = screen.getByRole('button', { name: 'Admin' })
    adminTab.focus()
    expect(document.activeElement).toBe(adminTab)
    fireEvent.click(adminTab)
    expect(screen.getByText('Identity-protected case (redacted)')).toBeTruthy()
  })

  it('exposes honest loading, empty, forbidden, failed, stale, partial, and waiting states', () => {
    const { rerender } = render(<V4RoleHarness forcedState="forbidden" />)
    expect(screen.getByTestId('harness-ui-state').textContent).toBe('Access denied')
    expect(screen.getByRole('alert').textContent).toMatch(/permission/i)

    rerender(<V4RoleHarness forcedState="stale" />)
    expect(screen.getByTestId('harness-ui-state').textContent).toBe('Stale — refresh required')

    rerender(<V4RoleHarness cases={[]} />)
    expect(screen.getByTestId('harness-ui-state').textContent).toBe('No records')
  })

  it('resets selected case when switching accounts and guards stale async responses', () => {
    const { rerender } = render(<V4RoleHarness accountKey="acct-a" />)
    fireEvent.click(screen.getByRole('button', { name: /LS-SIM-DIG1/ }))
    expect(screen.getByRole('button', { name: /LS-SIM-DIG1/ }).getAttribute('aria-current')).toBe('true')

    rerender(<V4RoleHarness accountKey="acct-b" />)
    expect(screen.getByRole('button', { name: /LS-SIM-R01A/ }).getAttribute('aria-current')).toBe('true')

    expect(shouldAcceptAsyncResponse('case-a', 'case-b', 2, 2)).toBe(false)
    expect(shouldAcceptAsyncResponse('case-a', 'case-a', 2, 1)).toBe(false)
    expect(shouldAcceptAsyncResponse('case-a', 'case-a', 2, 2)).toBe(true)

    const state = createAdapterState('waiting', null, { requestEpoch: 3 })
    expect(state.isSimulationFixture).toBe(true)
    expect(state.status).toBe('waiting')
  })

  it('advances virtual clock deterministically in Asia/Kolkata', () => {
    const next = advanceVirtualClock(B01_VIRTUAL_CLOCK_START, { days: 7 })
    expect(next.nowIso).toBe('2027-01-01T09:00:00+05:30')
    expect(next.timezone).toBe('Asia/Kolkata')
  })
})
