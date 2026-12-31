/** Colours, surfaces and small helpers shared by the officer screens. */
export const VISUAL_COLORS = {
  good: '#14896a',
  soon: '#d9952b',
  late: '#c23b49',
  none: '#a9bccc',
  brand: 'var(--ls-brand)',
} as const

export const PANEL = 'ls-panel rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)]'

/** Lighter start of each colour. Kept in the same hue, so a bar never turns grey. */
const LIGHT_START: Record<string, string> = {
  [VISUAL_COLORS.good]: '#4fbf9c',
  [VISUAL_COLORS.soon]: '#f0c06c',
  [VISUAL_COLORS.late]: '#e27a84',
  [VISUAL_COLORS.none]: '#c9d6e2',
  [VISUAL_COLORS.brand]: '#57a5c9',
}

/** A gentle light-to-full wash of one colour. */
export const softFill = (color: string) => `linear-gradient(90deg, ${LIGHT_START[color] ?? color}, ${color})`

/** Position of a case in the normal flow, 1 to 5. */
export function caseStep(status: string): number {
  switch ((status || '').toUpperCase()) {
    case 'ASSIGNED':
    case 'REOPENED':
      return 2
    case 'IN_PROGRESS':
    case 'ESCALATED':
      return 3
    case 'RESOLUTION_PENDING_REVIEW':
      return 4
    case 'RESOLVED':
    case 'CLOSED':
      return 5
    default:
      return 1
  }
}

export const hoursUntil = (iso: string) => (Date.parse(iso) - Date.now()) / 36e5
