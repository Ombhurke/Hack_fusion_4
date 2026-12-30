import { describe, expect, it } from 'vitest'
import {
  generateStructuredDraftText,
  isBoilerplateDraftDescription,
  isGenericPlaceholderTitle,
} from './agentDraftEngine'

describe('Sahayak draft placeholder title and boilerplate description guard', () => {
  it('treats New grievance draft and similar placeholders as generic titles', () => {
    expect(isGenericPlaceholderTitle('New grievance draft')).toBe(true)
    expect(isGenericPlaceholderTitle('Untitled grievance')).toBe(true)
    expect(isGenericPlaceholderTitle('Grievance draft')).toBe(true)
    expect(isGenericPlaceholderTitle('')).toBe(true)
    expect(isGenericPlaceholderTitle('Water pipeline leakage in Waghala, Nanded')).toBe(false)
  })

  it('flags conversational ready-to-review assistant replies as boilerplate descriptions', () => {
    expect(
      isBoilerplateDraftDescription(
        'Your grievance regarding the water pipeline leakage in Waghala, Nanded has been fully prepared and is ready for you to review and submit.',
      ),
    ).toBe(true)
    expect(
      isBoilerplateDraftDescription(
        'Drinking water pipeline is leaking heavily near Waghala chowk causing water wastage.',
      ),
    ).toBe(false)
  })

  it('never leaks New grievance draft or ready-to-review reply into generated draft text', async () => {
    const draft = await generateStructuredDraftText({
      messages: [
        {
          role: 'citizen',
          content: 'There is a water pipeline leakage in Waghala, Nanded causing heavy wastage.',
        },
        {
          role: 'assistant',
          content:
            'Your grievance regarding the water pipeline leakage in Waghala, Nanded has been fully prepared and is ready for you to review and submit.',
        },
      ],
      addressHint: 'Waghala, Nanded',
      language: 'en',
      hasAuthToken: false,
      langGraphDraft: {
        title: 'New grievance draft',
        description:
          'Your grievance regarding the water pipeline leakage in Waghala, Nanded has been fully prepared and is ready for you to review and submit.',
        ready_to_prefill: true,
      },
    })

    expect(draft.title.toLowerCase()).not.toBe('new grievance draft')
    expect(draft.title.toLowerCase()).toContain('water pipeline')
    expect(draft.description).not.toMatch(/has been fully prepared and is ready for you/i)
    expect(draft.description.toLowerCase()).toContain('water pipeline')
  })
})
