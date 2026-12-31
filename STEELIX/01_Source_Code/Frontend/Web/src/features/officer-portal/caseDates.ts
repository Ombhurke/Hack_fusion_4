import { useLocale } from '../../i18n/localeContextState'
import type { OfficerQueueCaseCardItem } from '../../types/officer'

/** Day and time in India, without seconds. */
export function useCaseDate() {
  const { language } = useLocale()
  return (iso: string) =>
    new Date(iso).toLocaleString(`${language}-IN`, {
      day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata',
    })
}

export const isOverdue = (item: Pick<OfficerQueueCaseCardItem, 'sla_due_at' | 'canonical_status'>) =>
  Boolean(item.sla_due_at) && !['RESOLVED', 'CLOSED'].includes(item.canonical_status) && Date.parse(item.sla_due_at as string) < Date.now()
