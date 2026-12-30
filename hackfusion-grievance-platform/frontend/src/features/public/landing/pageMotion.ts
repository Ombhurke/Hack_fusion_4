import gsap from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import Lenis from 'lenis'

/**
 * GSAP moves everything on the page except the story, which belongs to anime.js (storyTimeline.ts).
 * Lenis smooths the mouse wheel. Not called when the visitor wants less motion.
 */
export function startPageMotion(root: HTMLElement): () => void {
  gsap.registerPlugin(ScrollTrigger)
  const lenis = new Lenis({ anchors: true, allowNestedScroll: true })
  lenis.on('scroll', ScrollTrigger.update)
  const run = (time: number) => lenis.raf(time * 1000)
  gsap.ticker.add(run)
  gsap.ticker.lagSmoothing(0)

  const listeners = new AbortController()
  const { signal } = listeners
  const ctx = gsap.context((self) => {
    const all = (selector: string) => self.selector?.(selector) as HTMLElement[]

    gsap.from('[data-enter]', { y: 34, opacity: 0, duration: 1.1, ease: 'power3.out', stagger: 0.09, clearProps: 'all' })

    gsap.from('[data-tile]', {
      y: 48, duration: 0.8, ease: 'power2.out', stagger: 0.06, clearProps: 'all',
      scrollTrigger: { trigger: '[data-tiles]', start: 'top 82%', once: true },
    })

    // The line of a decision is drawn while the section scrolls by.
    gsap.from('[data-steps-line]', {
      scaleX: 0, ease: 'none', scrollTrigger: { trigger: '[data-steps]', start: 'top 85%', end: 'top 40%', scrub: 0.6 },
    })

    for (const element of all('[data-count]')) {
      const end = Number(element.dataset.count)
      if (!end) continue
      const value = { n: 0 }
      gsap.to(value, {
        n: end, duration: 1.4, ease: 'power2.out', snap: { n: 1 },
        onUpdate: () => { element.textContent = String(value.n) },
        scrollTrigger: { trigger: element, start: 'top 88%', once: true },
      })
    }

    // Slow picture behind, text in front.
    gsap.fromTo('[data-depth]', { yPercent: -6 }, {
      yPercent: 6, ease: 'none', scrollTrigger: { trigger: '[data-close]', start: 'top bottom', end: 'bottom bottom', scrub: true },
    })

    if (!window.matchMedia('(hover: hover) and (pointer: fine)').matches) return
    for (const button of all('[data-magnetic]')) {
      const [x, y] = ['x', 'y'].map((axis) => gsap.quickTo(button, axis, { duration: 0.5, ease: 'power3.out' }))
      button.addEventListener('pointermove', (event) => {
        const box = button.getBoundingClientRect()
        x((event.clientX - box.left - box.width / 2) * 0.22)
        y((event.clientY - box.top - box.height / 2) * 0.3)
      }, { signal })
      button.addEventListener('pointerleave', () => { x(0); y(0) }, { signal })
    }
  }, root)

  return () => {
    listeners.abort()
    ctx.revert()
    gsap.ticker.remove(run)
    gsap.ticker.lagSmoothing(500, 33)
    lenis.destroy()
  }
}
