import React from 'react'
import { useLocale } from '../../../i18n/localeContextState'

const STEPS = ['ai', 'rules', 'officer', 'record'] as const
/** Sensitive reports closed by software: none. AI proposal: 36 hours (DEC-036). Public statistics: groups of 5 or more. */
const LIMITS = [['0', 'limit1'], ['36', 'limit2'], ['5', 'limit3']] as const

export const TrustLayers: React.FC = () => {
  const { t } = useLocale()
  return (
    <section className="ld-section ld-trust" aria-labelledby="trust-title">
      <div className="ld-trust-head">
        <h2 id="trust-title">{t('publicHome.trust.title')}</h2>
        <p>{t('publicHome.trust.text')}</p>
      </div>
      <div data-steps-line className="ld-steps-line" aria-hidden="true" />
      <ol data-steps className="ld-steps">
        {STEPS.map((step) => (
          <li key={step} data-decides={step === 'officer'}>
            <h3>{t(`publicHome.trust.${step}.name`)}</h3>
            <p>{t(`publicHome.trust.${step}.text`)}</p>
          </li>
        ))}
      </ol>
      <div className="ld-limits">
        <h3>{t('publicHome.trust.limitsTitle')}</h3>
        <ul>
          {LIMITS.map(([number, text]) => (
            <li key={text}>
              <span className="sr-only">{number}</span>
              <span data-count={number} className="ld-number" aria-hidden="true">{number}</span>
              <span>{t(`publicHome.trust.${text}`)}</span>
            </li>
          ))}
        </ul>
      </div>
    </section>
  )
}
