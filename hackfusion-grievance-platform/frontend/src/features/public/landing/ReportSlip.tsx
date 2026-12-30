import React from 'react'
import { useLocale } from '../../../i18n/localeContextState'

const ROWS = [
  ['status.SUBMITTED', 'publicHome.slip.sent'],
  ['status.ASSIGNED', 'publicHome.slip.assigned'],
  ['status.IN_PROGRESS', 'publicHome.slip.progress'],
  ['status.RESOLVED', 'publicHome.slip.resolved'],
] as const

/** The example report of the story. It repeats what the chapters say, so screen readers skip it. */
export const ReportSlip: React.FC = () => {
  const { t } = useLocale()
  return (
    <div data-slip className="ld-slip" aria-hidden="true">
      <div data-slip-card className="ld-slip-card">
        <div className="ld-slip-head">
          <span>{t('publicHome.slip.example')}</span>
          <strong>{t('publicHome.slip.title')}</strong>
          <code className="notranslate">LS-2026-1042</code>
        </div>
        <ol>
          {ROWS.map(([status, detail]) => (
            <li key={status} data-slip-row>
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round">
                <path d="M12 2.5a9.5 9.5 0 1 1 0 19a9.5 9.5 0 1 1 0-19" />
                <path d="m7.6 12.4 3 3 5.8-6.4" />
              </svg>
              <span>
                <strong>{t(status)}</strong>
                <small>{t(detail)}</small>
              </span>
            </li>
          ))}
        </ol>
      </div>
    </div>
  )
}
