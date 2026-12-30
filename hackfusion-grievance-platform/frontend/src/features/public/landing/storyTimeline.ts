import { createTimeline, stagger, svg } from 'animejs'

/** Everything the 3D scene reads. The story writes all of it except `intro`, which belongs to the entrance. */
export interface SceneState {
  /** Where the camera is on its flight, on the clock of the story. */
  at: number
  night: number
  /** The lights of the example street. */
  lamp: number
  pin: number
  solved: number
  /** Share of the way that is drawn, and that the truck has driven. */
  route: number
  truck: number
  intro: number
  /** Replaces the flight. For the still pictures. */
  view?: View
}

export const startState = (): SceneState => ({ at: 0, night: 0, lamp: 0, pin: 0, solved: 0, route: 0, truck: 0, intro: 0 })

/*
 * The clock of the story is the scroll position: 100 ms for each hundredth of the screen height.
 * The hero takes 100, every chapter CHAPTER, and TAIL follows the last one (see landing.css).
 */
const CHAPTER = 125
const TAIL = 60
const middle = (chapter: number) => (100 + CHAPTER * (chapter - 0.5) - 50) * 100
export const STORY_LENGTH = (CHAPTER * 5 + TAIL) * 100

/**
 * Where the camera is, seen from the light of the example street. `east` and `south` say how far
 * beside the light it looks, as a share of the distance, so the light never leaves the picture.
 */
export interface View { east: number; south: number; distance: number; turn: number; tilt: number; shift: number; lift: number; tall: number }

/**
 * One flight around the example street: from the river down to the street, up along the way of the
 * truck, back down, and home over the river. `turn` (compass degrees) only ever goes one way, so the
 * camera never swings back. `shift`, `lift` (wide) and `tall` (tall screens) make room for the text.
 */
const FLIGHT: (View & { at: number })[] = [
  { at: 0, east: 0.05, south: 0.38, distance: 740, turn: 16, tilt: 15, shift: 0, lift: -0.12, tall: -0.17 },
  { at: middle(1), east: 0, south: 0, distance: 240, turn: 2, tilt: 46, shift: 0.1, lift: 0, tall: 0.14 },
  { at: middle(2), east: 0, south: 0, distance: 112, turn: -24, tilt: 50, shift: 0.1, lift: 0.02, tall: 0.17 },
  { at: middle(3), east: 0.24, south: -0.16, distance: 480, turn: -52, tilt: 36, shift: 0.07, lift: 0.03, tall: 0.12 },
  { at: middle(4), east: 0.03, south: 0, distance: 92, turn: -80, tilt: 37, shift: 0.1, lift: 0.02, tall: 0.17 },
  { at: middle(5), east: 0.02, south: 0, distance: 76, turn: -97, tilt: 33, shift: 0.1, lift: 0.02, tall: 0.17 },
  { at: STORY_LENGTH, east: 0.02, south: 0.47, distance: 640, turn: -138, tilt: 27, shift: 0, lift: -0.05, tall: -0.05 },
]
const KEYS = ['east', 'south', 'distance', 'turn', 'tilt', 'shift', 'lift', 'tall'] as const
/** Distance is blended by ratio: coming closer from 600 m to 300 m looks as fast as from 60 m to 30 m. */
const flat = (key: (typeof KEYS)[number], value: number) => (key === 'distance' ? Math.log(value) : value)

/** A smooth curve through all points of the flight. It slows down only at the two ends. */
export function viewAt(at: number): View {
  const time = Math.min(STORY_LENGTH, Math.max(0, at))
  const i = Math.min(FLIGHT.length - 2, FLIGHT.filter((p) => p.at <= time).length - 1)
  const [p, q] = [FLIGHT[i], FLIGHT[i + 1]]
  const span = q.at - p.at
  const t = (time - p.at) / span
  const speed = (n: number, key: (typeof KEYS)[number]) =>
    n === 0 || n === FLIGHT.length - 1 ? 0 : (flat(key, FLIGHT[n + 1][key]) - flat(key, FLIGHT[n - 1][key])) / (FLIGHT[n + 1].at - FLIGHT[n - 1].at)
  const view = {} as View
  for (const key of KEYS) {
    const value = flat(key, p[key]) * (2 * t ** 3 - 3 * t ** 2 + 1) + speed(i, key) * span * (t ** 3 - 2 * t ** 2 + t)
      + flat(key, q[key]) * (3 * t ** 2 - 2 * t ** 3) + speed(i + 1, key) * span * (t ** 3 - t ** 2)
    view[key] = key === 'distance' ? Math.exp(value) : value
  }
  return view
}

/** The scene in the middle of each chapter. The still pictures show the same moments. */
export const CHAPTER_STATES: Partial<Omit<SceneState, 'view'>>[] = [
  { at: middle(1), night: 1 },
  { at: middle(2), night: 1, pin: 1 },
  { at: middle(3), night: 1, pin: 1, route: 1, truck: 0.12 },
  { at: middle(4), night: 1, pin: 1, route: 1, truck: 1 },
  { at: middle(5), night: 1, pin: 1, route: 1, truck: 1, lamp: 1, solved: 1 },
]

/**
 * One anime.js timeline for the 3D scene, the report slip and the chapter texts. It never runs by
 * itself: ScrollTrigger tells it where to stand, so scrolling back plays the story backwards.
 */
export function createStoryTimeline(root: HTMLElement, state: SceneState) {
  const all = (selector: string) => root.querySelectorAll(selector)
  const story = createTimeline({ autoplay: false, defaults: { ease: 'inOutSine' } })
  const scene = (values: Partial<Omit<SceneState, 'view'>>, from: number, to: number, ease = 'inOutSine') => story.add(state, { ...values, duration: to - from, ease }, from)
  const fade = (selector: string, from: number, to: number, opacity: [number, number]) =>
    story.add(all(selector), { opacity, duration: to - from, ease: 'linear' }, from)

  // The camera moves exactly as fast as the visitor scrolls. The curve itself is in FLIGHT.
  scene({ at: STORY_LENGTH }, 0, STORY_LENGTH, 'linear')

  fade('[data-hero]', 2800, 5800, [1, 0])
  scene({ night: 1 }, 2800, 8000)
  fade('[data-scrim]', 4600, 7600, [0, 1])
  fade('[data-story-head]', 5800, 7600, [0, 1])

  scene({ pin: 1 }, middle(2) - 5000, middle(2) - 2000, 'outCubic')
  scene({ route: 1 }, middle(2) + 5200, middle(3) - 800)
  scene({ truck: 1 }, middle(3) - 2400, middle(4) - 1400, 'inOutSine')

  // Old tubes flicker before they stay on.
  story.add(state, { lamp: [0, 0.7, 0.15, 0.85, 0.5, 1], duration: 2400, ease: 'linear' }, middle(5) - 5600)
  scene({ solved: 1 }, middle(5) - 3200, middle(5) - 1400)

  // Morning, and home over the river.
  fade('[data-slip]', middle(5) + 1400, middle(5) + 3000, [1, 0])
  fade('[data-scrim]', middle(5) + 2600, STORY_LENGTH - 2200, [1, 0])
  scene({ night: 0 }, middle(5) + 2600, STORY_LENGTH - 800)
  fade('[data-morning]', STORY_LENGTH - 2600, STORY_LENGTH - 400, [0, 1])

  root.querySelectorAll('[data-chapter]').forEach((chapter, i) => {
    const at = middle(i + 1)
    story
      .add(chapter.querySelectorAll('[data-word]'), { opacity: [0, 1], y: ['0.5em', '0em'], duration: 1800, delay: stagger(200), ease: 'outSine' }, at - 4800)
      .add(chapter.querySelectorAll('[data-text]'), { opacity: [0, 1], y: ['1rem', '0rem'], duration: 2000, ease: 'outSine' }, at - 3800)
      .add(chapter, { opacity: [1, 0], duration: 1600, ease: 'linear' }, at + 2400)
  })

  // The slip gets one line for each thing that happened.
  story.add(all('[data-slip-card]'), { opacity: [0, 1], y: ['2.5rem', '0rem'], duration: 2800, ease: 'outSine' }, middle(2) - 3600)
  root.querySelectorAll('[data-slip-row]').forEach((row, i) => {
    const at = [middle(2) - 2200, middle(3) - 2200, middle(4) - 2200, middle(5) - 2600][i]
    story
      .add(row, { opacity: [0.32, 1], duration: 900, ease: 'linear' }, at)
      .add(svg.createDrawable(row.querySelectorAll('path')), { draw: ['0 0', '0 1'], duration: 1200, ease: 'outSine' }, at + 200)
  })

  return story
}
