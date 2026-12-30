'use client'
import React, { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import gsap from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import { useAccessibility } from '../../../accessibility/accessibilityContextState'
import { useLocale } from '../../../i18n/localeContextState'
import { buildLoginUrlWithReturn } from '../../../routes/routeRegistry'
import { openSahayak } from './openSahayak'
import { ReportSlip } from './ReportSlip'
import { canRunCity } from './stageMode'
import { TrackForm } from './TrackForm'

const CHAPTERS = ['c1', 'c2', 'c3', 'c4', 'c5'] as const

/** Splits a heading into words that enter one after the other. */
const Words: React.FC<{ text: string }> = ({ text }) => {
  const { isGoogleTranslated } = useLocale()
  // Google translates each piece of text by itself, so a split sentence would come out wrong.
  if (isGoogleTranslated) return <span data-word className="inline-block">{text}</span>
  return text.split(' ').map((word, i) => (
    <React.Fragment key={i}>
      <span data-word className="inline-block">{word}</span>{' '}
    </React.Fragment>
  ))
}

export const CityStage: React.FC = () => {
  const { t } = useLocale()
  const { effectiveReducedMotion, preferences } = useAccessibility()
  const stage = useRef<HTMLElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const [contextLost, setContextLost] = useState(false)
  const [ready, setReady] = useState(false)
  const hydrated = useSyncExternalStore(
    () => () => {},
    () => true,
    () => false,
  )
  const able = hydrated && !contextLost && canRunCity()
  const setAble = (next: boolean) => {
    if (!next) setContextLost(true)
  }
  const live = able && !effectiveReducedMotion && !preferences.highContrast

  useEffect(() => {
    const root = stage.current
    const target = canvas.current
    if (!live || !root || !target) return
    let stopped = false
    let stop = () => {}
    void (async () => {
      try {
        const [{ createCityScene }, { createStoryTimeline, startState, STORY_LENGTH }] = await Promise.all([import('./cityScene'), import('./storyTimeline')])
        if (stopped) return
        const state = startState()
        const scene = await createCityScene(target, state, window.innerWidth < 700)
        if (stopped) return scene.dispose()
        const story = createStoryTimeline(root, state)
        gsap.registerPlugin(ScrollTrigger)
        const ctx = gsap.context(() => {
          const clock = { at: 0 }
          gsap.to(clock, {
            at: STORY_LENGTH,
            ease: 'none',
            onUpdate: () => {
              story.seek(clock.at)
              scene.invalidate()
            },
            // The hero can be taller than the screen (small phones, large text). The story waits for its end.
            scrollTrigger: { trigger: '[data-hero]', start: 'bottom bottom', endTrigger: root, end: 'bottom bottom', scrub: 0.7 },
          })
          gsap.from(state, { intro: 0.4, duration: 2.4, ease: 'power3.out', onUpdate: scene.invalidate })
        }, root)
        const resizer = new ResizeObserver(scene.resize)
        resizer.observe(target.parentElement as HTMLElement)
        const onPointer = (event: PointerEvent) => {
          if (event.pointerType === 'mouse' && window.scrollY < root.offsetHeight) scene.point((event.clientX / window.innerWidth) * 2 - 1, (event.clientY / window.innerHeight) * 2 - 1)
        }
        window.addEventListener('pointermove', onPointer, { passive: true })
        const lost = () => setAble(false)
        target.addEventListener('webglcontextlost', lost)
        setReady(true)
        stop = () => {
          window.removeEventListener('pointermove', onPointer)
          target.removeEventListener('webglcontextlost', lost)
          resizer.disconnect()
          ctx.revert()
          story.revert()
          scene.dispose()
        }
      } catch (error) {
        console.warn('The 3D city could not start, the still pictures stay.', error)
        if (!stopped) setAble(false)
      }
    })()
    return () => {
      stopped = true
      setReady(false)
      stop()
    }
  }, [live])

  return (
    <section ref={stage} className="ld-stage" data-live={live} data-ready={ready} aria-labelledby="landing-title">
      <div className="ld-view">
        <picture>
          <source media="(max-aspect-ratio: 1/1)" srcSet="/images/landing/hero-tall.webp" />
          <img src="/images/landing/hero.webp" alt="" fetchPriority="high" className="ld-poster" />
        </picture>
        {live ? (
          <>
            <canvas ref={canvas} className="ld-canvas" aria-hidden="true" />
            <div data-scrim className="ld-scrim" />
            <div data-morning className="ld-morning" />
            <ReportSlip />
          </>
        ) : null}
      </div>

      <div className="ld-hero" data-hero>
        <div className="ld-hero-copy">
          <h1 id="landing-title" data-enter>{t('publicHome.hero.title')}</h1>
          <p data-enter className="ld-lead">{t('publicHome.hero.lead')}</p>
          <div data-enter className="ld-actions">
            <a data-magnetic href={buildLoginUrlWithReturn('/portal/report')} className="ld-button ld-button-main">{t('publicHome.hero.report')}</a>
            <button data-magnetic type="button" onClick={openSahayak} className="ld-button ld-button-quiet">{t('publicHome.hero.ask')}</button>
          </div>
        </div>
        <div className="ld-hero-foot">
          <p className="ld-credit">
            {t('publicHome.hero.credit')}{' '}
            <a href="/city/nanded-CREDITS.txt" className="notranslate">{t('publicHome.hero.creditLink')}</a>
          </p>
          <TrackForm />
        </div>
      </div>

      <div id="how-it-works" className="ld-story" aria-labelledby="story-title" role="group">
        <div data-story-head className="ld-story-head">
          <h2 id="story-title">{t('publicHome.story.title')}</h2>
          <p>{t('publicHome.story.example')}</p>
          <a href="#report">{t('publicHome.story.skip')}</a>
        </div>
        {CHAPTERS.map((chapter, i) => (
          <article key={chapter} data-chapter className="ld-chapter">
            {live ? null : <img src={`/images/landing/story-${i + 1}.webp`} alt={t(`publicHome.story.${chapter}.alt`)} loading="lazy" width={1280} height={800} />}
            <div className="ld-chapter-text">
              <h3>{live ? <Words text={t(`publicHome.story.${chapter}.title`)} /> : t(`publicHome.story.${chapter}.title`)}</h3>
              <p data-text>{t(`publicHome.story.${chapter}.text`)}</p>
            </div>
          </article>
        ))}
      </div>
    </section>
  )
}
