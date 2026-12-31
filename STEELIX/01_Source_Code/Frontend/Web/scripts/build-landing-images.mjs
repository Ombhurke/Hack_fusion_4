// Draws the still pictures of the landing page with its own 3D scene.
// The photos of the service cards are not made here: see ServiceBento.tsx.
// Start the dev server on a free port, then run: node scripts/build-landing-images.mjs http://127.0.0.1:5199
import { mkdirSync, writeFileSync } from 'node:fs'
import { chromium } from '@playwright/test'

const base = process.argv[2] ?? 'http://127.0.0.1:5199'
const OUT = new URL('../public/images/landing/', import.meta.url)
mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch({ channel: 'chrome', args: ['--ignore-gpu-blocklist'] })
const page = await browser.newPage()
page.on('pageerror', (error) => { throw error })
await page.route('**/blank.html', (route) => route.fulfill({ contentType: 'text/html', body: '<div id="box"><canvas></canvas></div>' }))
await page.goto(`${base}/blank.html`)
const states = await page.evaluate(async () => {
  const [{ createCityScene }, story] = await Promise.all([import('/src/features/public/landing/cityScene.ts'), import('/src/features/public/landing/storyTimeline.ts')])
  const canvas = document.querySelector('canvas')
  const state = story.startState()
  const { resize } = await createCityScene(canvas, state, false)
  window.shoot = async (width, height, values) => {
    Object.assign(state, story.startState(), { view: undefined }, values)
    document.querySelector('#box').style.cssText = `width:${width / devicePixelRatio}px;height:${height / devicePixelRatio}px`
    resize()
    const blob = await new Promise((done) => canvas.toBlob(done, 'image/webp', 0.8))
    return btoa(new Uint8Array(await blob.arrayBuffer()).reduce((s, b) => s + String.fromCharCode(b), ''))
  }
  return story.CHAPTER_STATES.map((chapter) => ({ ...chapter, view: { ...story.viewAt(chapter.at), shift: 0 } }))
})
const save = async (name, ...shot) => {
  const bytes = Buffer.from(await page.evaluate((a) => window.shoot(...a), shot), 'base64')
  writeFileSync(new URL(`${name}.webp`, OUT), bytes)
  console.log(name, Math.round(bytes.length / 1024), 'KB')
}
/** Looks at a place of the map (metres). The light of the story stands at -14, -323. */
const from = (x, z, distance, turn, tilt, lift = 0) => ({ view: { east: (x + 14) / distance, south: (z + 323) / distance, distance, turn, tilt, shift: 0, lift, tall: lift } })

await save('hero', 1920, 1200, {})
await save('hero-tall', 860, 1840, {})
for (const [i, state] of states.entries()) await save(`story-${i + 1}`, 1280, 800, state)
const street = { night: 1, ...from(-14, -322, 96, -72, 34) }
await save('before', 1440, 810, street)
await save('after', 1440, 810, { ...street, lamp: 1 })
await save('night', 1920, 1080, { night: 1, lamp: 1, ...from(-60, -260, 640, 26, 14, -0.24) })
await browser.close()
