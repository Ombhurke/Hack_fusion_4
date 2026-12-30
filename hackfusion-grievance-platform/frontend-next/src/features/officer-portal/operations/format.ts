import type { BadgeTone } from '../../../components/ui'

export const SEVERITY_TONE: Record<string, BadgeTone> = { CRITICAL: 'danger', HIGH: 'danger', MEDIUM: 'warning', LOW: 'neutral' }
export const PRIORITY_COLORS: Record<string, string> = {
  CRITICAL: '#a5202c', HIGH: '#c25a10', MEDIUM: '#8a6a00', LOW: '#3f6f8f',
}

export function humanize(value: string) {
  const text = value.replace(/^app\./, '').replace(/[._]+/g, ' ').trim().toLowerCase()
  return text.charAt(0).toUpperCase() + text.slice(1)
}

export function formatAge(iso: string, now = Date.now()) {
  const seconds = Math.round((now - Date.parse(iso)) / 1000)
  if (!Number.isFinite(seconds)) return 'Not recorded'
  const past = seconds >= 0
  const s = Math.abs(seconds)
  const text = s < 60 ? `${s}s` : s < 3600 ? `${Math.round(s / 60)} min` : s < 172_800 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86_400)} days`
  return past ? `${text} ago` : `in ${text}`
}

export function formatDuration(ms: number | null) {
  if (ms === null) return 'Not recorded'
  if (ms < 1000) return `${ms} ms`
  return ms < 90_000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms / 60_000)} min`
}

export const formatTime = (iso: string) =>
  new Date(iso).toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit' })
