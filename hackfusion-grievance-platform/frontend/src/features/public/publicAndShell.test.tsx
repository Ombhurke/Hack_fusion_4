import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { EmergencyCallButton } from '../../components/EmergencyCallButton'
import { EmptyStateCard, ErrorStateCard, LoadingStateCard } from '../../components/SystemStates'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { CitizenAssistantPage } from '../citizen-portal/CitizenAssistantPage'
import {
  AccessibilityStatementPage,
  HelpAndSupportPage,
  PrivacyPolicyPage,
  TermsOfUsePage,
} from './PolicyAndSupportPages'
import { PublicTrackPage } from './PublicTrackPage'
import { ServicesDirectoryPage } from './ServicesDirectoryPage'

function wrapProviders(ui: React.ReactElement) {
  return (
    <AccessibilityProvider>
      <LocaleProvider>{ui}</LocaleProvider>
    </AccessibilityProvider>
  )
}

describe('LokSuno Public, Support, AI Shell & System States', () => {
  it('renders EmergencyCallButton as a direct tel:112 link', () => {
    render(<EmergencyCallButton />)
    const link = screen.getByRole('link', { name: /Call 112/i })
    expect(link).toHaveAttribute('href', 'tel:112')
  })

  it('renders ServicesDirectoryPage and detail view', () => {
    render(wrapProviders(<ServicesDirectoryPage />))
    expect(screen.getByRole('heading', { name: /Services & Departments/i })).toBeInTheDocument()
    expect(screen.getByText('Water supply')).toBeInTheDocument()

    render(wrapProviders(<ServicesDirectoryPage slug="water-supply" />))
    expect(screen.getByRole('link', { name: /Start this grievance/i })).toHaveAttribute(
      'href',
      '/login',
    )
  })

  it('renders PublicTrackPage, Help, Privacy, Terms, and Accessibility pages', () => {
    render(wrapProviders(<PublicTrackPage />))
    expect(screen.getByRole('heading', { name: /Track a Grievance/i })).toBeInTheDocument()

    render(wrapProviders(<HelpAndSupportPage />))
    expect(screen.getByRole('heading', { name: /Help, FAQ & Human Support/i })).toBeInTheDocument()

    render(wrapProviders(<PrivacyPolicyPage />))
    expect(screen.getByRole('heading', { name: /Privacy Policy/i })).toBeInTheDocument()

    render(wrapProviders(<TermsOfUsePage />))
    expect(screen.getByRole('heading', { name: /Terms of Use/i })).toBeInTheDocument()

    render(wrapProviders(<AccessibilityStatementPage />))
    expect(screen.getByRole('heading', { name: /Accessibility Statement/i })).toBeInTheDocument()
  })

  it('renders CitizenAssistantPage with live Case Intelligence AI controls and Call 112 bypass', () => {
    render(<CitizenAssistantPage initialVoiceMode={true} />)
    expect(screen.getByRole('heading', { name: /LokSuno Voice Assistant/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Prepare AI Draft & Triage/i })).toBeDisabled()
    expect(screen.getByRole('button', { name: /Start Voice Dictation/i })).toBeInTheDocument()
  })

  it('renders Loading, Empty, and HTTP Error system states with recovery actions', () => {
    render(
      <>
        <LoadingStateCard />
        <EmptyStateCard
          title="No grievances"
          description="Submit your first request."
          primaryAction={{ label: 'New grievance', href: '/' }}
        />
        <ErrorStateCard code={403} primaryAction={{ label: 'Go back', href: '/' }} />
        <ErrorStateCard code="offline" />
      </>,
    )
    expect(screen.getByText('Loading information')).toBeInTheDocument()
    expect(screen.getByText('No grievances')).toBeInTheDocument()
    expect(screen.getByText('Access denied (403)')).toBeInTheDocument()
    expect(screen.getByText('You are currently offline')).toBeInTheDocument()
  })

  it('pins WorkspaceShell masthead and sidebar while scrolling only the right-side main pane', () => {
    const { container } = render(
      wrapProviders(
        <WorkspaceShell
          workspaceLabel="OFFICER WORKSPACE"
          navItems={[{ id: 'queue', label: 'Work Queue', active: true }]}
          userLabel="officer@nanded.gov.in"
        >
          <div>Scrollable content</div>
        </WorkspaceShell>,
      ),
    )

    const shellRoot = container.firstElementChild as HTMLElement
    const header = screen.getByRole('banner')
    const aside = container.querySelector('aside') as HTMLElement
    const main = screen.getByRole('main')

    expect(shellRoot.className).toContain('lg:h-screen')
    expect(shellRoot.className).toContain('lg:overflow-hidden')
    expect(header.className).toContain('sticky')
    expect(header.className).toContain('shrink-0')
    expect(aside.className).toContain('lg:h-full')
    expect(aside.className).toContain('lg:overflow-hidden')
    expect(main.className).toContain('lg:overflow-y-auto')
  })
})
