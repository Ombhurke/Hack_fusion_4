/* LokSuno Static Application Shell Service Worker (I7)
 * Caches ONLY static shell & public assets.
 * NEVER caches /api/ routes, Supabase requests, or Authorization-bearing requests.
 */
const SHELL_CACHE = 'loksuno-shell-v1'
const SHELL_ASSETS = ['/', '/index.html', '/manifest.webmanifest']

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE).then((cache) => cache.addAll(SHELL_ASSETS)).catch(() => undefined),
  )
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((k) => k !== SHELL_CACHE).map((k) => caches.delete(k))),
      ),
  )
})

self.addEventListener('fetch', (event) => {
  const { request } = event
  if (request.method !== 'GET') return

  const url = new URL(request.url)
  if (
    url.pathname.startsWith('/api/') ||
    url.hostname.includes('supabase.co') ||
    request.headers.has('Authorization')
  ) {
    // Bypass cache completely for authenticated / API / Supabase traffic
    return
  }

  if (url.origin !== self.location.origin) return

  event.respondWith(
    caches.match(request).then(
      (cached) =>
        cached ||
        fetch(request).then((networkResponse) => {
          if (networkResponse && networkResponse.status === 200 && networkResponse.type === 'basic') {
            const copy = networkResponse.clone()
            void caches.open(SHELL_CACHE).then((cache) => cache.put(request, copy))
          }
          return networkResponse
        }),
    ),
  )
})
