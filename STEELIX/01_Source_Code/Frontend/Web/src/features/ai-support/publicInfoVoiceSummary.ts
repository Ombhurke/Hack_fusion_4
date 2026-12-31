import { createTranslator } from '../../i18n/i18n'
import type { LanguageCode } from '../../types/citizen'
import type { PublicInformationResultPayload } from './supportTypes'

export function formatPublicInfoVoiceSummary(
  info: PublicInformationResultPayload,
  locale: LanguageCode = 'en',
): string {
  const { t } = createTranslator(undefined, locale)
  const parts: string[] = [
    `${t('publicInfo.voiceSummaryPrefix')} ${info.verification_summary}.`,
  ]
  if (info.jurisdiction) {
    parts.push(`${t('publicInfo.jurisdictionLabel')}: ${info.jurisdiction}.`)
  }
  parts.push(`${t('publicInfo.checkedAtLabel')}: ${info.checked_at_display}.`)
  return parts.join(' ')
}
