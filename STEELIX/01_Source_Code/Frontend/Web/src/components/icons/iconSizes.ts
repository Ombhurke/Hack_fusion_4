/** Standard Lucide icon stroke width across LokSuno Geist UI. */
export const DEFAULT_ICON_STROKE = 1.75

/** Optical pixel sizes for consistent icon hierarchy. */
export const ICON_SIZE = {
  xs: 12,
  sm: 14,
  md: 16,
  nav: 18,
  section: 20,
  feature: 24,
  empty: 36,
  hero: 44,
} as const

export type IconSizeKey = keyof typeof ICON_SIZE
