'use client'
import React from 'react'
import { useLocale } from '../../../i18n/localeContextState'
import { openSahayak } from './openSahayak'

const COMMONS = 'https://commons.wikimedia.org/wiki/File:'
const CC = 'https://creativecommons.org/licenses/'

/**
 * The six categories of serviceCatalog.ts with a real photo each. The order fills the grid without a gap.
 * `focus` is the height of the photo that stays visible. The licences ask for the credit below the cards.
 */
const TILES = [
  { slug: 'street-lighting', focus: '62%', author: 'Alishagera27', file: 'A_night_in_the_streets_of_Pondicherry!.jpg', licence: 'CC BY-SA 4.0', terms: 'by-sa/4.0' },
  { slug: 'water-supply', focus: '62%', author: 'McKay Savage', file: 'India_-_Colours_of_India_-_014_-_Water_pots_lined_up_for_filling_(1396028598).jpg', licence: 'CC BY 2.0', terms: 'by/2.0' },
  { slug: 'roads-transport', focus: '52%', author: 'Sbb1413', file: 'Potholes_(1_November_2026).jpg', licence: 'CC BY-SA 3.0', terms: 'by-sa/3.0' },
  { slug: 'sanitation', focus: '62%', author: 'pradip paswan', file: 'City_kolkata_Municipal_Corporation.jpg', licence: 'CC BY-SA 4.0', terms: 'by-sa/4.0' },
  { slug: 'environment', focus: '45%', author: 'Deepak Patil', file: 'Tree_fallen_in_May_2010_Storms_in_Pune_-_panoramio.jpg', licence: 'CC BY-SA 3.0', terms: 'by-sa/3.0' },
  { slug: 'animal-husbandry', focus: '42%', author: 'AVasanth (WMF)', file: 'Stray_dog_in_the_streets_of_Pune.jpg', licence: 'CC BY 4.0', terms: 'by/4.0' },
] as const

export const ServiceBento: React.FC = () => {
  const { t } = useLocale()
  return (
    <section id="report" className="ld-section" aria-labelledby="services-title">
      <div className="ld-section-head">
        <h2 id="services-title">{t('publicHome.services.title')}</h2>
        <a href="/services" className="ld-link">{t('publicHome.services.all')}</a>
      </div>
      <div data-tiles className="ld-bento">
        {TILES.map(({ slug, focus }) => (
          <a key={slug} data-tile href={`/services/${slug}`} className={`ld-tile ld-tile-${slug}`}>
            <img src={`/images/landing/${slug}.webp`} alt="" loading="lazy" decoding="async" width={1280} height={960} style={{ objectPosition: `50% ${focus}` }} />
            <div className="ld-tile-text">
              <h3>{t(`publicHome.services.${slug}.name`)}</h3>
              <p>{t(`publicHome.services.${slug}.text`)}</p>
            </div>
          </a>
        ))}
        <div data-tile className="ld-tile ld-tile-sahayak">
          <div className="ld-tile-text">
            <h3>{t('publicHome.services.unsureTitle')}</h3>
            <p>{t('publicHome.services.unsureText')}</p>
            <button data-magnetic type="button" onClick={openSahayak} className="ld-button ld-button-main">{t('publicHome.hero.ask')}</button>
          </div>
          <div className="ld-chat">
            <small>{t('publicHome.slip.example')}</small>
            <p>{t('publicHome.services.chatUser')}</p>
            <p>{t('publicHome.services.chatReply')}</p>
          </div>
        </div>
      </div>
      <p className="ld-photo-credit notranslate">
        {t('publicHome.services.photos')}{' '}
        {TILES.map(({ slug, author, file, licence, terms }, i) => (
          <React.Fragment key={slug}>
            {i ? ', ' : ''}
            <a href={COMMONS + file}>{author}</a> (<a href={`${CC}${terms}/`}>{licence}</a>)
          </React.Fragment>
        ))}
      </p>
    </section>
  )
}
