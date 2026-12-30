/**
 * Unified negation-aware natural-language decision parser for optional evidence prompts (B01).
 *
 * Shared by text AND voice handlers across English, Hindi, and Marathi so phrases like
 * "I have no photo", "Don't upload a photo", or "Can I submit without a photograph?"
 * are never misread as affirmative consent simply because the word "photo" appears.
 */

export type EvidenceChoiceDecision =
  | 'accept'
  | 'decline'
  | 'question_or_edit'
  | 'ambiguous'

const QUESTION_OR_EDIT_PATTERNS: RegExp[] = [
  /\?/,
  /\b(why|what|how|when|where|can i change|want to change|change the|edit the|update the|fix the|wrong location|different location|change location|modify|instead|cancel|stop|how many|status of)\b/i,
  /(क्यों|कसे|काय|बदल|बदलना|सुधार|स्थान बदल|ठिकाण बदल|रद्द|कितनी|कितने|किती)/,
]

const DECLINE_PATTERNS: RegExp[] = [
  /\b(no|nope|nah|nahi|nai|nako|skip|without|none|neither)\b/i,
  /\b(don['’]?t|do not|dont|cannot|can['’]?t|haven['’]?t|have no|no photo|no image|no pic|no picture|no file|no attachment|no evidence|not now|not needed|continue without|proceed without|submit without|fill without|fill form now|skip photo|skip upload)\b/i,
  /(नहीं|नाही|नको|बिना\s*फोटो|फोटो\s*नहीं|फोटो\s*नाही|फोटोशिवाय|फोटो\s*शिवाय|आगे\s*बढ़ें|पुढे\s*जा|छोड़ दें|सोडून\s*द्या)/,
]

const ACCEPT_PATTERNS: RegExp[] = [
  /\b(yes|yeah|yep|sure|okay|ok|please upload|i want to upload|i want to attach|i will upload|i have a photo|attach photo|upload photo|upload it|add photo|add image|add evidence|go ahead and upload)\b/i,
  /(^|\s)(haan|han|ha|ho|hoy)(\s|$|[.,!])/i,
  /(हाँ|हां|होय|हो|जी\s*हाँ|फोटो\s*अपलोड|फोटो\s*जोड|फोटो\s*जोडू|फोटो\s*दाखव|पुरावा\s*जोड)/,
]

export function classifyEvidenceChoice(rawText: string): EvidenceChoiceDecision {
  const text = rawText.trim()
  if (!text) return 'ambiguous'

  // Special case: "Can I submit without a photograph?" is a clear decline intent, not just a question.
  const asksToSkipWithout =
    /\b(submit|proceed|continue|fill|go ahead)\b.*\bwithout\b.*\b(photo|photograph|image|picture|pic|file|evidence|attachment)\b/i.test(
      text,
    ) ||
    /(बिना\s*(फोटो|तस्वीर|सबूत)|फोटो\s*शिवाय|फोटोशिवाय)/.test(text)
  if (asksToSkipWithout) {
    return 'decline'
  }

  // Meta-questions, location edits, or task switches leave the photo gate cleanly.
  if (QUESTION_OR_EDIT_PATTERNS.some((re) => re.test(text))) {
    return 'question_or_edit'
  }

  // Check decline BEFORE accept so "No, don't upload a photo" / "I have no photo" always declines.
  if (DECLINE_PATTERNS.some((re) => re.test(text))) {
    return 'decline'
  }

  if (ACCEPT_PATTERNS.some((re) => re.test(text))) {
    return 'accept'
  }

  return 'ambiguous'
}

export function isEvidenceUploadDoneIntent(rawText: string): boolean {
  const text = rawText.trim()
  if (!text) return false
  if (QUESTION_OR_EDIT_PATTERNS.some((re) => re.test(text))) return false
  return /\b(done|fill|submit|ready|finish|skip|proceed|continue|no more|that's all)\b/i.test(text)
}
