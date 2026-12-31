import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { Map as LeafletMap } from 'leaflet'
import { act, useEffect } from 'react'
import { MapContainer, useMap } from 'react-leaflet'
import { afterEach, expect, it, vi } from 'vitest'
import { TalukaIssuePins, type TalukaPin } from './TalukaIssuePins'
import { cityCase } from './testData'

afterEach(cleanup)
const pin = (n: number, category_name = 'Water Supply', lat = 19.15, lon = 77.3, priority = 'MEDIUM'): TalukaPin => ({
  record: cityCase({ grievance_id: `g${n}`, tracking_ref: `LS-T-${n}`, title: `Problem ${n}`, category_name, priority }), lat, lon, approximate: false,
})
let map: LeafletMap | null = null
const view = (pins: TalukaPin[], onSelectCase = vi.fn(), selectedId: string | null = null) => (
  <MapContainer center={[19.15, 77.3]} zoom={15} zoomAnimation={false} ref={(m) => { map = m }}>
    <TalukaIssuePins pins={pins} selectedId={selectedId} talukaName={() => 'Nanded'} onSelectCase={onSelectCase} />
  </MapContainer>
)
const pinsShown = () => document.querySelectorAll('.loksuno-map-pin').length

it('groups similar issues at one place, and keeps other kinds and places apart', () => {
  render(view([pin(1), pin(2, 'Water Supply', 19.15005), pin(3, 'Water Supply', 19.15, 77.3, 'HIGH'), pin(4, 'Road Repair'), pin(5, 'Water Supply', 19.2)]))
  expect(screen.getByText('3 similar grievances, Water pipeline, highest priority high')).toBeInTheDocument()
  expect(pinsShown()).toBe(3)
})

it('separates near places when someone zooms in, but never one exact place', () => {
  render(view([pin(1), pin(2), pin(3, 'Water Supply', 19.1509)]))
  expect(screen.getByText(/^3 similar/)).toBeInTheDocument()
  act(() => { map!.setZoom(18) })
  expect(screen.getByText(/^2 similar/)).toBeInTheDocument()
  expect(pinsShown()).toBe(2)
  // From far away, pins that would cover each other share one.
  act(() => { map!.setZoom(9) })
  expect(screen.getByText(/^3 similar/)).toBeInTheDocument()
  expect(pinsShown()).toBe(1)
})

it('regroups when the page itself moves the map, as Focus pins and a selection do', () => {
  const Jump = ({ to }: { to: number }) => {
    const leaflet = useMap()
    useEffect(() => { leaflet.setView([19.15, 77.3], to, { animate: false }) }, [leaflet, to])
    return null
  }
  const page = (to: number) => (
    <MapContainer center={[19.15, 77.3]} zoom={9} zoomAnimation={false}>
      <Jump to={to} />
      <TalukaIssuePins pins={[pin(1), pin(2), pin(3, 'Water Supply', 19.1509)]} selectedId={null} talukaName={() => 'Nanded'} onSelectCase={vi.fn()} />
    </MapContainer>
  )
  const { rerender } = render(page(9))
  expect(screen.getByText(/^3 similar/)).toBeInTheDocument()
  rerender(page(18))
  expect(screen.getByText(/^2 similar/)).toBeInTheDocument()
})

it('lists a group, also what arrives while it is open, and selects the one that is clicked', async () => {
  const onSelectCase = vi.fn()
  const { rerender } = render(view([pin(1), pin(2)], onSelectCase))
  fireEvent.click(document.querySelector('.loksuno-map-pin')!)
  await screen.findByRole('button', { name: /Problem 2/ })
  expect(onSelectCase).not.toHaveBeenCalled()
  rerender(view([pin(1), pin(2), pin(3)], onSelectCase))
  fireEvent.click(await screen.findByRole('button', { name: /Problem 3/ }))
  expect(onSelectCase).toHaveBeenCalledWith('g3')
  await waitFor(() => expect(screen.queryByRole('button', { name: /Problem 2/ })).toBeNull())
})

it('selects a single issue at once and names the selected one', () => {
  const onSelectCase = vi.fn()
  const { rerender } = render(view([pin(1)], onSelectCase))
  fireEvent.click(document.querySelector('.loksuno-map-pin')!)
  expect(onSelectCase).toHaveBeenCalledWith('g1')
  rerender(view([pin(1), pin(2)], onSelectCase, 'g2'))
  expect(document.querySelector('.leaflet-tooltip')).toHaveTextContent('Problem 2')
  expect(pinsShown()).toBe(1)
})
