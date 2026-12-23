import { describe, expect, it } from 'vitest'
import { extractCitizenIssueText } from './agentDraftEngine'

describe('extractCitizenIssueText', () => {
  it('excludes unrelated how-to and off-topic turns when a civic problem is present', () => {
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
        content: 'Order me two headphones',
      },
      {
        role: 'citizen',
        content: 'I am not receiving any Free food. Which department should I fill grievance too.',
      },
    ])

    expect(extracted).toContain('not receiving any Free food')
    expect(extracted.toLowerCase()).not.toContain('headphones')
    expect(extracted.toLowerCase()).not.toContain('ai feature')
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
})
