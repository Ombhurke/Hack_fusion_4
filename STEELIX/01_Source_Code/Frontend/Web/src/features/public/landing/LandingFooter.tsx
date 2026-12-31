import React from 'react'
import { LokSunoLogo } from '../../../components/LokSunoLogo'
import { useLocale } from '../../../i18n/localeContextState'
import { buildLoginUrlWithReturn } from '../../../routes/routeRegistry'

const COLUMNS = [
  ['citizens', [['/track', 'track'], ['/services', 'allServices'], ['/login', 'signIn'], ['/register', 'register'], ['/help', 'help']]],
  ['staff', [['/admin/login', 'admin']]],
  ['about', [['/policies/privacy', 'privacy'], ['/policies/terms', 'terms'], ['/accessibility', 'accessibility']]],
] as const

export const LandingFooter: React.FC = () => {
  const { t } = useLocale()
  return (
    <footer data-close className="ld-close">
      <div className="ld-close-call">
        <img data-depth src="/images/landing/night.webp" alt="" loading="lazy" width={1920} height={1080} className="ld-close-city" />
        <h2>{t('publicHome.close.title')}</h2>
        <p>{t('publicHome.close.text')}</p>
        <div className="ld-actions">
          <a data-magnetic href={buildLoginUrlWithReturn('/portal/report')} className="ld-button ld-button-lamp">{t('publicHome.hero.report')}</a>
          <a data-magnetic href="/services" className="ld-button ld-button-line">{t('publicHome.close.services')}</a>
        </div>
      </div>
      <nav aria-label={t('publicNav.footerAria')} className="ld-foot">
        <div>
          <LokSunoLogo compact inverted />
          <a href="tel:112" className="ld-emergency">{t('publicHome.footer.emergency')}</a>
        </div>
        {COLUMNS.map(([group, links]) => (
          <div key={group}>
            <h3>{t(`publicHome.footer.${group}`)}</h3>
            <ul>
              {links.map(([href, label]) => <li key={href}><a href={href}>{t(`publicHome.footer.${label}`)}</a></li>)}
              {/* Required by the map licences (ODbL, Mini Skyline). */}
              {group === 'about' ? <li><a href="/city/nanded-CREDITS.txt" className="notranslate">{t('publicHome.hero.creditLink')}</a></li> : null}
            </ul>
          </div>
        ))}
      </nav>
    </footer>
  )
}
