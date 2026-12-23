const IST_OFFSET_MS = 330 * 60 * 1000 // UTC+05:30 (India Standard Time, no DST)

function pad2(n: number): string {
  return String(n).padStart(2, '0')
}

/**
 * Formats an instant strictly as an IST (Asia/Kolkata, UTC+05:30) civil
 * `datetime-local` string (`YYYY-MM-DDTHH:mm`), independent of browser TZ.
 */
export function toIstDateTimeLocal(date: Date): string {
  const istMs = date.getTime() + IST_OFFSET_MS
  const ist = new Date(istMs)
  return (
    `${ist.getUTCFullYear()}-${pad2(ist.getUTCMonth() + 1)}-${pad2(ist.getUTCDate())}` +
    `T${pad2(ist.getUTCHours())}:${pad2(ist.getUTCMinutes())}`
  )
}

/**
 * Returns a default future IST `datetime-local` cutover string (`+minutesAhead`).
 */
export function defaultFutureIstDateTimeLocal(
  now: Date = new Date(),
  minutesAhead = 60,
): string {
  return toIstDateTimeLocal(new Date(now.getTime() + minutesAhead * 60 * 1000))
}

/**
 * Parses an IST civil `datetime-local` string (`YYYY-MM-DDTHH:mm`) strictly as
 * UTC+05:30 and converts it to a canonical UTC ISO-8601 string, or `null` if invalid.
 */
export function parseIstDateTimeLocalToIso(value: string): string | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(value.trim())
  if (!match) return null
  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  const hour = Number(match[4])
  const minute = Number(match[5])
  if (
    month < 1 ||
    month > 12 ||
    day < 1 ||
    day > 31 ||
    hour < 0 ||
    hour > 23 ||
    minute < 0 ||
    minute > 59
  ) {
    return null
  }
  const asUtcMs = Date.UTC(year, month - 1, day, hour, minute)
  // Reject overflow dates such as 2026-02-31
  const verify = new Date(asUtcMs)
  if (
    verify.getUTCFullYear() !== year ||
    verify.getUTCMonth() + 1 !== month ||
    verify.getUTCDate() !== day
  ) {
    return null
  }
  return new Date(asUtcMs - IST_OFFSET_MS).toISOString()
}

/**
 * Formats an ISO-8601 instant explicitly in IST (`Asia/Kolkata`) for UI display.
 */
export function formatIstDisplay(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return `${new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date)} IST`
}
