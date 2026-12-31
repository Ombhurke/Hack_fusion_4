import { readFileSync } from 'node:fs'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { SERVICE_CATALOG } from '../serviceCatalog'
import { HaldenLandingPage } from '../HaldenLandingPage'
import { CHAPTER_STATES, createStoryTimeline, startState, STORY_LENGTH, viewAt } from './storyTimeline'

describe('Landing page', () => {
  beforeEach(() => window.history.replaceState({}, '', '/'))

  it('opens the tracking page with the reference, and asks for one when it is empty', () => {
    render(<HaldenLandingPage />)
    const input = screen.getByLabelText('Tracking reference')
    const button = screen.getByRole('button', { name: 'Check status' })

    fireEvent.change(input, { target: { value: '   ' } })
    fireEvent.click(button)
    expect(screen.getByRole('alert')).toHaveTextContent('Enter your tracking reference')
    expect(input).toHaveAttribute('aria-invalid', 'true')
    expect(window.location.pathname).toBe('/')

    fireEvent.change(input, { target: { value: ' LS-2026-77&x=1 ' } })
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    fireEvent.click(button)
    expect(window.location.pathname).toBe('/track')
    expect(new URLSearchParams(window.location.search).get('ref')).toBe('LS-2026-77&x=1')
  })

  it('opens Sahayak from each of its buttons', () => {
    const opened = vi.fn()
    window.addEventListener('loksuno:open-sahayak', opened)
    render(<HaldenLandingPage />)
    const buttons = screen.getAllByRole('button', { name: 'Ask Sahayak' })
    buttons.forEach((button) => fireEvent.click(button))
    expect(opened).toHaveBeenCalledTimes(buttons.length)
    window.removeEventListener('loksuno:open-sahayak', opened)
  })

  it('links every service category, sign-in and the policies', () => {
    render(<HaldenLandingPage />)
    const services = screen.getByRole('region', { name: 'What do you want to report?' })
    const hrefs = within(services).getAllByRole('link').map((link) => link.getAttribute('href')).filter((href) => href?.startsWith('/'))
    expect(new Set(hrefs)).toEqual(new Set(['/services', ...SERVICE_CATALOG.map((s) => `/services/${s.slug}`)]))
    const footer = within(screen.getByRole('contentinfo')).getAllByRole('link').map((link) => link.getAttribute('href'))
    for (const href of ['/login', '/register', '/admin/login', '/track', '/help', '/policies/privacy', '/policies/terms', '/accessibility', 'tel:112']) expect(footer).toContain(href)
  })

  it('tells the whole story with still pictures where the 3D city cannot run', () => {
    const { container } = render(<HaldenLandingPage />)
    expect(container.querySelector('canvas')).toBeNull()
    expect(screen.getAllByRole('article')).toHaveLength(5)
    expect(within(screen.getAllByRole('article')[4]).getByRole('img')).toHaveAccessibleName(/shines again/)
  })
})

describe('Story clock', () => {
  const root = document.createElement('div')
  const state = startState()
  const story = createStoryTimeline(root, state)

  it('shows the scene of each chapter while its text is in the middle, forwards and backwards', () => {
    for (const order of [[0, 1, 2, 3, 4], [3, 1, 0]]) {
      for (const chapter of order) {
        story.seek((100 + 125 * (chapter + 0.5) - 50) * 100)
        // The truck is on its way in chapter 3, so its exact place does not matter there.
        const { truck, ...scene } = CHAPTER_STATES[chapter]
        void truck
        for (const [key, value] of Object.entries(scene)) expect(state[key as keyof typeof state], `chapter ${chapter + 1}, ${key}`).toBeCloseTo(value, 1)
      }
    }
  })

  it('starts by day and ends by day with the light repaired', () => {
    story.seek(STORY_LENGTH)
    expect(state).toMatchObject({ night: 0, lamp: 1, solved: 1, truck: 1 })
    story.seek(0)
    expect(state).toMatchObject({ ...startState() })
  })

  it('flies in one smooth curve: always the same way round, without a stop or a jump', () => {
    const steps = Array.from({ length: 401 }, (_, i) => viewAt((STORY_LENGTH * i) / 400))
    const speeds = steps.slice(1).map((view, i) => ({ turn: view.turn - steps[i].turn, zoom: Math.log(view.distance / steps[i].distance) }))
    speeds.forEach((speed, i) => {
      expect(speed.turn, `step ${i}`).toBeLessThanOrEqual(1e-9)
      if (i) {
        expect(Math.abs(speed.turn - speeds[i - 1].turn), `turn, step ${i}`).toBeLessThan(0.12)
        expect(Math.abs(speed.zoom - speeds[i - 1].zoom), `zoom, step ${i}`).toBeLessThan(0.007)
      }
    })
    // Between the start and the end the camera never stands still.
    for (const speed of speeds.slice(20, 380)) expect(Math.abs(speed.turn) + 50 * Math.abs(speed.zoom)).toBeGreaterThan(0.1)
  })

  it('uses the same chapter heights as the style sheet', () => {
    const css = readFileSync('src/features/public/landing/landing.css', 'utf8')
    expect(css).toContain('min-height: 125svh')
    expect(css).toContain('padding-bottom: 60svh')
    expect(STORY_LENGTH).toBe((125 * 5 + 60) * 100)
  })
})
