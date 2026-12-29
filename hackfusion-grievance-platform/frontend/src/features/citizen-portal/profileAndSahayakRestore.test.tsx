import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  CHAT_CACHE_TTL_MS,
  loadSavedConversations,
  purgeUserChatHistory,
  upsertSavedConversation,
} from '../ai-support/chatHistoryStorage'
import { ProfileScreen } from './ProfileScreen'
import type { CitizenProfile } from '../../types/citizen'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'

vi.mock('../../services/loksunoApi', async () => {
  const actual = await vi.importActual<typeof import('../../services/loksunoApi')>(
    '../../services/loksunoApi',
  )
  return {
    ...actual,
    fetchContactVerificationStatus: vi.fn().mockResolvedValue([
      {
        channel: 'phone',
        available: false,
        provider: 'unavailable',
        reason: 'SMS OTP delivery is not configured in this environment.',
        assistance_path: '/help',
      },
    ]),
    updateMyProfile: vi.fn(),
  }
})

const BASE_PROFILE: CitizenProfile = {
  id: '00000000-0000-0000-0000-000000000001',
  email: 'citizen@example.test',
  display_name: 'Aarav Deshmukh',
  preferred_language: 'en',
  profile_complete: false,
  profile_fields_complete: false,
  submission_eligible: false,
  missing_profile_requirements: ['contact_phone', 'home_locality', 'home_postal_code', 'phone_verification'],
  account_role: 'citizen',
  country_code: 'IN',
  home_state_name: 'Maharashtra',
  email_verified: true,
  phone_verified: false,
  phone_otp_available: false,
  phone_otp_unavailable_reason: 'SMS OTP delivery is not configured in this environment.',
}

describe('chatHistoryStorage security and expiration', () => {
  beforeEach(() => {
    window.localStorage.clear()
  })

  it('strips precise coordinates, enforces per-user isolation, expires old caches, and purges cleanly', () => {
    upsertSavedConversation('user-a', {
      id: 'c1',
      sessionId: 'sess-1',
      messages: [
        {
          id: 'm1',
          role: 'citizen',
          content: 'Pothole at 18.52040, 73.85670 near bus stop',
          grievanceDraft: {
            title: 'Road pothole',
            description: 'Large pothole near 18.52040, 73.85670 stop',
          },
        },
      ],
    })

    const userALoaded = loadSavedConversations('user-a')
    expect(userALoaded).toHaveLength(1)
    expect(userALoaded[0].messages[0].content).not.toContain('18.52040')
    expect(userALoaded[0].messages[0].grievanceDraft?.description).not.toContain('18.52040')
    expect(loadSavedConversations('user-b')).toHaveLength(0)

    // Expire manually and confirm auto-removal
    const rawKey = 'loksuno_sahayak_history_v2:user:user-a'
    const stored = JSON.parse(window.localStorage.getItem(rawKey) ?? '[]')
    stored[0].expiresAt = Date.now() - CHAT_CACHE_TTL_MS
    window.localStorage.setItem(rawKey, JSON.stringify(stored))
    expect(loadSavedConversations('user-a')).toHaveLength(0)

    upsertSavedConversation('user-a', {
      id: 'c2',
      sessionId: 'sess-2',
      messages: [{ id: 'm2', role: 'citizen', content: 'Streetlight broken' }],
    })
    purgeUserChatHistory('user-a')
    expect(loadSavedConversations('user-a')).toHaveLength(0)
  })
})

describe('ProfileScreen verification and settings experience', () => {
  it('shows honest unavailable OTP state, completion checklist, and all 5 settings sections', async () => {
    render(
      <AccessibilityProvider>
        <LocaleProvider>
          <ProfileScreen
            profile={BASE_PROFILE}
            isFirstTimeSetup={false}
            jurisdictions={[
              {
                id: 'jur-haveli',
                jurisdiction_code: 'MH-PN-HV',
                name: 'Haveli',
                jurisdiction_level: 'TALUKA',
                parent_jurisdiction_id: 'dist-pune',
                district_name: 'Pune',
              },
            ]}
            districts={[
              {
                id: 'dist-pune',
                jurisdiction_code: 'MH-PN',
                name: 'Pune',
                jurisdiction_level: 'DISTRICT',
              },
            ]}
            onSaved={vi.fn()}
          />
        </LocaleProvider>
      </AccessibilityProvider>,
    )

    expect(screen.getByText('Account settings')).toBeInTheDocument()
    expect(screen.getByText(/Email verified/i)).toBeInTheDocument()
    expect(screen.getByText(/SMS OTP verification is currently unavailable/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Send OTP/i })).toBeDisabled()
    expect(screen.getByRole('button', { name: /Account & contact/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Personal details/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Home area & language/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Security/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Privacy & consent/i })).toBeInTheDocument()

    // Switch to Home area and verify no hardcoded Nagpur default
    fireEvent.click(screen.getByRole('button', { name: /Home area & language/i }))
    expect(screen.queryByDisplayValue(/Nagpur/i)).not.toBeInTheDocument()
  })
})
