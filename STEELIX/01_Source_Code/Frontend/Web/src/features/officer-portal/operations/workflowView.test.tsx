import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { AgenticCommandCenterPage } from '../AgenticCommandCenterPage'
import { MAPS } from './cityMap'
import { cityCase, event } from './testData'
import type { CityCase, OperationsEvent } from './operationsApi'

const live = vi.hoisted(() => ({ events: [] as OperationsEvent[], cases: null as CityCase[] | null }))

vi.mock('../../../services/authService', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../../services/authService')>(),
  processAuthCallbackAndRestoreSession: async () => ({ session: { isAuthenticated: true } }),
  subscribeCitizenAuthState: () => () => undefined,
}))

vi.mock('./CivicCity', () => ({ CivicCity: ({ map, cityOnly }: { map: { id: string }; cityOnly: boolean }) => <div>City {map.id}{cityOnly ? ', some issues hidden' : ''}</div> }))
vi.mock('./NandedTalukaMap', () => ({ NandedTalukaMap: ({ mode }: { mode: string }) => <div>Taluka {mode}</div> }))
vi.mock('./operationsApi', async (importOriginal) => ({
  ...await importOriginal<typeof import('./operationsApi')>(),
  fetchExecution: () => new Promise(() => {}),
}))
vi.mock('./useOperationsFeed', async (importOriginal) => ({
  ...await importOriginal<typeof import('./useOperationsFeed')>(),
  useOperationsFeed: () => ({
    city: {
      grievances: live.cases ?? [cityCase({ recent_events: [event({ event_type: 'agent.execution.completed', status: 'completed', source_group: 'group3_agent' })] })],
      returned: 1,
      total_in_scope: 1,
    },
    events: live.events,
    errors: [],
    status: 'live',
  }),
}))

afterEach(() => {
  live.events = []
  live.cases = null
  cleanup()
  vi.restoreAllMocks()
})

it('updates the selected workflow from a poll before case history refreshes', async () => {
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
  const page = render(<AgenticCommandCenterPage />)
  const views = within(await screen.findByRole('group', { name: 'Map' }))
  fireEvent.click(views.getByRole('button', { name: 'Workflow 3D' }))
  await screen.findByText('2D Workflow Map (Fallback)')
  fireEvent.change(screen.getByRole('combobox', { name: 'Grievance' }), { target: { value: 'g1' } })

  const notice = event({ event_type: 'CITIZEN_COMPLETED', delivery_status: 'SENT', source_group: 'group4_work_order' })
  live.events = [notice]
  page.rerender(<AgenticCommandCenterPage />)
  expect(screen.getByRole('button', { name: /in progress resolution notification/i })).toBeInTheDocument()

  live.events = [{ ...notice, delivery_status: 'DELIVERED' }]
  page.rerender(<AgenticCommandCenterPage />)
  expect(screen.getByRole('button', { name: /completed resolution notification/i })).toBeInTheDocument()
})

it('keeps five map choices and opens the workflow with the selected case’s recorded state', async () => {
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
  render(<AgenticCommandCenterPage />)

  const views = within(await screen.findByRole('group', { name: 'Map' }))
  expect(views.getAllByRole('button')).toHaveLength(6)
  fireEvent.click(views.getByRole('button', { name: /Nanded Map/ }))
  expect(screen.getByText('Taluka pins')).toBeInTheDocument()
  fireEvent.click(views.getByRole('button', { name: /Hotspot Map/ }))
  expect(screen.getByText('Taluka hotspot')).toBeInTheDocument()
  for (const map of MAPS) {
    fireEvent.click(views.getByTitle(map.name))
    expect(screen.getByText('City ' + map.id)).toBeInTheDocument()
  }

  fireEvent.click(views.getByRole('button', { name: 'Workflow 3D' }))
  expect(await screen.findByText('2D Workflow Map (Fallback)')).toBeInTheDocument()
  expect(views.getAllByRole('button', { pressed: true })).toEqual([views.getByRole('button', { name: 'Workflow 3D' })])
  expect(screen.getByRole('button', { name: /idle analyze grievance/i })).toBeInTheDocument()
  fireEvent.change(screen.getByRole('combobox', { name: 'Grievance' }), { target: { value: 'g1' } })
  expect(screen.getByRole('button', { name: /completed analyze grievance/i })).toBeInTheDocument()

  fireEvent.click(views.getByRole('button', { name: /Hotspot Map/ }))
  expect(screen.getByText('Taluka hotspot')).toBeInTheDocument()
  expect(screen.queryByText('2D Workflow Map (Fallback)')).toBeNull()
})

it('opens the map that has the pin when an issue in the list is clicked', async () => {
  const at = (latitude: number, longitude: number) => ({ position: { latitude, longitude, accuracy_metres: 5 }, pending_approvals: 1 })
  live.cases = [cityCase({ ...at(19.3, 77.3), tracking_ref: 'LS-FAR' }), cityCase({ ...at(19.1121, 77.2925), grievance_id: 'g2', tracking_ref: 'LS-CAMPUS' })]
  render(<AgenticCommandCenterPage />)
  fireEvent.click(within(await screen.findByRole('group', { name: 'Map' })).getByTitle(MAPS[0].name))
  expect(screen.getByText('City hazur')).toBeInTheDocument()
  const list = within(screen.getByRole('region', { name: 'Needs attention' }))
  fireEvent.click(list.getByText('LS-FAR'))
  expect(screen.getByText('Taluka pins')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'City view' }))
  expect(screen.getByText('City hazur')).toBeInTheDocument()
  fireEvent.click(within(screen.getByRole('region', { name: 'Needs attention' })).getByText('LS-CAMPUS'))
  expect(screen.getByText('City sggs')).toBeInTheDocument()
})
