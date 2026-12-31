/**
 * Normalizes FastAPI / REST error response bodies into a concise, human-readable string.
 * Never renders "[object Object]" for validation error arrays or structured detail objects.
 */
export function extractApiErrorDetail(payload: unknown, fallback: string): string {
  if (!payload || typeof payload !== 'object') {
    return fallback
  }
  const detail = (payload as { detail?: unknown; message?: unknown }).detail
  if (typeof detail === 'string' && detail.trim()) {
    return detail.trim()
  }
  if (Array.isArray(detail) && detail.length > 0) {
    const parts = detail
      .map((item) => {
        if (typeof item === 'string' && item.trim()) return item.trim()
        if (item && typeof item === 'object') {
          const entry = item as { msg?: unknown; message?: unknown; loc?: unknown }
          const msg =
            typeof entry.msg === 'string'
              ? entry.msg.trim()
              : typeof entry.message === 'string'
                ? entry.message.trim()
                : ''
          const loc = Array.isArray(entry.loc)
            ? entry.loc
                .filter((segment) => segment !== 'body')
                .map((segment) => String(segment))
                .join('.')
            : ''
          if (msg && loc) return `${loc}: ${msg}`
          if (msg) return msg
        }
        return ''
      })
      .filter(Boolean)
    if (parts.length > 0) return parts.join('; ')
  }
  if (detail && typeof detail === 'object') {
    const obj = detail as { message?: unknown; detail?: unknown; errors?: unknown }
    if (typeof obj.message === 'string' && obj.message.trim()) {
      return obj.message.trim()
    }
    if (typeof obj.detail === 'string' && obj.detail.trim()) {
      return obj.detail.trim()
    }
    if (Array.isArray(obj.errors) && obj.errors.length > 0) {
      return extractApiErrorDetail({ detail: obj.errors }, fallback)
    }
  }
  const topMsg = (payload as { message?: unknown }).message
  if (typeof topMsg === 'string' && topMsg.trim()) {
    return topMsg.trim()
  }
  return fallback
}
