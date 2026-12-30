'use client'
import React, { useState } from 'react'
import { useLocale } from '../../../i18n/localeContextState'

export const BeforeAfter: React.FC = () => {
  const { t } = useLocale()
  const [share, setShare] = useState(50)
  return (
    <section className="ld-section ld-proof" aria-labelledby="proof-title">
      <div className="ld-proof-text">
        <h2 id="proof-title">{t('publicHome.proof.title')}</h2>
        <p>{t('publicHome.proof.text')}</p>
      </div>
      <figure>
        <div className="ld-compare" style={{ '--share': `${share}%` } as React.CSSProperties}>
          <img src="/images/landing/after.webp" alt="" loading="lazy" width={1440} height={810} />
          <img src="/images/landing/before.webp" alt="" loading="lazy" width={1440} height={810} className="ld-before" />
          <span className="ld-compare-name">{t('publicHome.proof.before')}</span>
          <span className="ld-compare-name ld-compare-after">{t('publicHome.proof.after')}</span>
          <input type="range" min={0} max={100} value={share} onChange={(event) => setShare(Number(event.target.value))} aria-label={t('publicHome.proof.slider')} />
          <span className="ld-handle" aria-hidden="true" />
        </div>
        <figcaption>{t('publicHome.proof.note')}</figcaption>
      </figure>
    </section>
  )
}
