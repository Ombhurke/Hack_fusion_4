import { describe, expect, it } from 'vitest'
import { classifyEvidenceChoice, isEvidenceUploadDoneIntent } from './evidenceDecision'
import { resolveCurrentPageMetadata } from './pageContext'

describe('B01 unified negation-aware evidence choice parser', () => {
  it('never treats negative phrases containing "photo" as affirmative consent', () => {
    expect(classifyEvidenceChoice('I have no photo.')).toBe('decline')
    expect(classifyEvidenceChoice("Don't upload a photo")).toBe('decline')
    expect(classifyEvidenceChoice('Can I submit without a photograph?')).toBe('decline')
    expect(classifyEvidenceChoice('Proceed without photo')).toBe('decline')
    expect(classifyEvidenceChoice('no')).toBe('decline')
    expect(classifyEvidenceChoice('फोटो नाही')).toBe('decline')
    expect(classifyEvidenceChoice('बिना फोटो आगे बढ़ें')).toBe('decline')
  })

  it('recognizes explicit affirmative consent across EN/HI/MR', () => {
    expect(classifyEvidenceChoice('Yes, upload a photo')).toBe('accept')
    expect(classifyEvidenceChoice('sure')).toBe('accept')
    expect(classifyEvidenceChoice('haan')).toBe('accept')
    expect(classifyEvidenceChoice('होय')).toBe('accept')
    expect(classifyEvidenceChoice('हाँ')).toBe('accept')
  })

  it('routes meta-questions and location edits out of the photo prompt', () => {
    expect(classifyEvidenceChoice('I want to change the location before uploading.')).toBe(
      'question_or_edit',
    )
    expect(classifyEvidenceChoice('Why do you need a photo?')).toBe('question_or_edit')
    expect(isEvidenceUploadDoneIntent('Why do you need a photo?')).toBe(false)
    expect(isEvidenceUploadDoneIntent('done')).toBe(true)
  })

  it('keeps ambiguous replies ambiguous without assuming consent', () => {
    expect(classifyEvidenceChoice('maybe later')).toBe('ambiguous')
  })
})

describe('B05 current-page AI assistant metadata', () => {
  it('returns Sahayak AI Assistant metadata instead of generic create_grievance fallback', () => {
    const meta = resolveCurrentPageMetadata('/assistant', '', 'en')
    expect(meta.context.page_title).toBe('Sahayak AI Assistant')
    expect(meta.context.help_topic).toBe('ai_assistant')
    expect(meta.quickActions[0].tourId).toBeUndefined()
  })
})
