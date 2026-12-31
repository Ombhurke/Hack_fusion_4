import { describe, expect, it } from 'vitest'
import {
  extractCitizenIssueText,
  isBoilerplateDraftDescription,
  looksLikeCivicProblem,
  matchCategoryFromCatalog,
  matchJurisdictionFromText,
} from './agentDraftEngine'
import type { CategoryMasterItem, JurisdictionItem } from '../../types/citizen'

const SAMPLE_CATEGORIES: CategoryMasterItem[] = [
  {
    category_id: 'C010',
    category_name: 'Street Lighting and Electricity',
    subcategory: 'Exposed wire / electrical hazard',
    responsible_department_id: 'dept-elec',
    responsible_department_code: 'D005',
    responsible_department_name: 'Electricity Distribution Department',
    sla_days: 1,
    default_priority: 'CRITICAL',
    sensitive: true,
    identity_hiding: true,
  },
  {
    category_id: 'C025',
    category_name: 'Food and Civil Supplies',
    subcategory: 'Ration shop service grievance',
    responsible_department_id: 'dept-food',
    responsible_department_code: 'D012',
    responsible_department_name: 'Food and Civil Supplies Department',
    sla_days: 7,
    default_priority: 'MEDIUM',
    sensitive: false,
    identity_hiding: false,
  },
]

describe('extractCitizenIssueText', () => {
  it('excludes structural website how-to turns without relying on keyword tables', () => {
    const extracted = extractCitizenIssueText([
      {
        role: 'citizen',
        content: 'Hey Can you guide me on how I can use ai feature of this website',
      },
      {
        role: 'assistant',
        content: 'I am your LokSuno Sahayak AI assistant!',
      },
      {
        role: 'citizen',
        content: 'I am not receiving any Free food.',
      },
    ])

    expect(extracted).toContain('not receiving any Free food')
    expect(extracted.toLowerCase()).not.toContain('ai feature')
  })

  it('drops greetings, GPS echoes, and retry messages from noisy chats', () => {
    const extracted = extractCitizenIssueText([
      { role: 'citizen', content: 'Heey How Are you' },
      {
        role: 'citizen',
        content:
          'Now government said that it will provide Free food to everyone. But I did not got any free food.',
      },
      {
        role: 'citizen',
        content: 'Use my live GPS location: Nagpur Rural Taluka, Nagpur, Maharashtra, 441111, India.',
      },
      { role: 'citizen', content: 'What do you mean you failed idiot.' },
      { role: 'citizen', content: 'Try again.' },
      { role: 'citizen', content: 'Try again now.' },
    ])

    expect(extracted).toContain('free food')
    expect(extracted.toLowerCase()).not.toContain('heey')
    expect(extracted.toLowerCase()).not.toContain('live gps')
    expect(extracted.toLowerCase()).not.toContain('try again')
    expect(extracted.toLowerCase()).not.toContain('idiot')
  })

  it('still extracts regular civic problems cleanly', () => {
    const extracted = extractCitizenIssueText([
      {
        role: 'citizen',
        content: 'Hello, there is a burst water pipe near Station Road in Nanded',
      },
    ])

    expect(extracted).toContain('burst water pipe')
    expect(extracted).toContain('Station Road')
  })

  it('does not route live GPS phrases to Electricity / Exposed Wire (C010)', () => {
    const matched = matchCategoryFromCatalog(
      'Use my live GPS location: Nagpur Rural Taluka, Nagpur, Maharashtra, 441111, India.',
      SAMPLE_CATEGORIES,
    )
    expect(matched).toBeNull()
  })

  it('detects legacy boilerplate draft descriptions', () => {
    expect(
      isBoilerplateDraftDescription(
        'Civic grievance reported near Nagpur Rural Taluka: Heey How Are you.',
      ),
    ).toBe(true)
    expect(
      isBoilerplateDraftDescription(
        'A burst drinking water pipeline has been leaking for 3 days near Vazirabad Chowk.',
      ),
    ).toBe(false)
  })

  it('rejects non-civic punctuation/emoticon inputs like ":)" and matches explicit Taluka without "Bharat Nagar" -> "Nagar" collision', () => {
    expect(looksLikeCivicProblem(':)')).toBe(false)
    expect(looksLikeCivicProblem('ok')).toBe(false)
    expect(looksLikeCivicProblem('fallen electric pole')).toBe(true)

    const statewideJurisdictions: JurisdictionItem[] = [
      {
        id: 'jur-nagar',
        jurisdiction_code: 'MH-AHILYANAGAR-NAGAR',
        name: 'Nagar',
        jurisdiction_level: 'TALUKA',
      },
      {
        id: 'jur-nagpur-rural',
        jurisdiction_code: 'MH-NAGPUR-RURAL',
        name: 'Nagpur (Rural)',
        jurisdiction_level: 'TALUKA',
      },
      {
        id: 'jur-nagpur-urban',
        jurisdiction_code: 'MH-NAGPUR-URBAN',
        name: 'Nagpur (Urban)',
        jurisdiction_level: 'TALUKA',
      },
    ]

    const matched = matchJurisdictionFromText(
      'Bharat Nagar, Nagpur, Nagpur Urban Taluka',
      statewideJurisdictions,
    )
    expect(matched?.name).toBe('Nagpur (Urban)')
  })
})
