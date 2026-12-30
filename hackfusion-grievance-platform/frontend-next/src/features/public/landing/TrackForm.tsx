'use client'
import React, { useState } from 'react'
import { useLocale } from '../../../i18n/localeContextState'
import { navigateSpa } from '../../ai-support/tourEngine'

export const TrackForm: React.FC = () => {
  const { t } = useLocale()
  const [reference, setReference] = useState('')
  const [missing, setMissing] = useState(false)

  const check = (event: React.FormEvent) => {
    event.preventDefault()
    const trimmed = reference.trim()
    if (!trimmed) return setMissing(true)
    navigateSpa(`/track?ref=${encodeURIComponent(trimmed)}`)
  }

  return (
    <form data-enter onSubmit={check} noValidate className="ld-track">
      <h2>{t('publicHome.hero.trackTitle')}</h2>
      <div className="ld-track-row">
        <label htmlFor="home-track-ref" className="sr-only">{t('publicHome.hero.trackLabel')}</label>
        <input
          id="home-track-ref"
          value={reference}
          onChange={(event) => {
            setReference(event.target.value)
            setMissing(false)
          }}
          placeholder={t('publicHome.hero.trackPlaceholder')}
          autoComplete="off"
          aria-invalid={missing}
          aria-describedby={missing ? 'home-track-error' : undefined}
        />
        <button type="submit">{t('publicHome.hero.trackButton')}</button>
      </div>
      {missing ? <p id="home-track-error" role="alert">{t('publicHome.hero.trackError')}</p> : null}
    </form>
  )
}
