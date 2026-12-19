/// @ts-nocheck
const CACHE_VERSION = 'nexuswatch-v3';
const API_CACHE = 'nexuswatch-api-v3';
const STATIC_CACHE = 'nexuswatch-static-v3';

// Injected at build time by scripts/inject-sw-manifest.js
const PRECACHE_ASSETS = []; // __PRECACHE_INJECT__

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(STATIC_CACHE).then((cache) => {
      if (PRECACHE_ASSETS.length > 0) {
        return cache.addAll(PRECACHE_ASSETS);
      }
    })
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((key) => key !== STATIC_CACHE && key !== API_CACHE && key !== CACHE_VERSION)
          .map((key) => caches.delete(key))
      )
    )
  );
  self.clients.claim();
});

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);

  // Never cache auth or chat API routes — always network-only
  if (url.pathname.startsWith('/api/auth/') || url.pathname === '/api/chat') {
    event.respondWith(fetch(event.request));
    return;
  }

  // Live API: every fallback is stale, even a copy cached seconds ago.
  // Keep legacy API freshness behavior unchanged.
  if (url.origin === self.location.origin && url.pathname.startsWith('/api/v2/')) {
    event.respondWith(networkFirstWithCache(event.request, API_CACHE, true));
    return;
  }

  // API routes: network-first with stale fallback
  if (url.pathname.startsWith('/api/')) {
    event.respondWith(networkFirstWithCache(event.request, API_CACHE));
    return;
  }

  // External assets: let the browser handle natively (no SW interception)
  // This avoids caching 503 error responses that stick in the browser cache
  if (url.origin !== self.location.origin) {
    return;
  }

  // The call download, /data and /data/* on this origin: network-first with
  // stale fallback, as the API above. It is API data under another path,
  // rebuilt every day, and the static branch below is cache-first with no
  // expiry, which would pin a reader to the first copy they ever fetched. It
  // sits before the navigate branch, which stores every response as
  // /index.html, so opening the CSV cannot become the offline page. After the
  // origin check, so another site's /data/ path is never intercepted.
  if (url.pathname === '/data' || url.pathname.startsWith('/data/')) {
    event.respondWith(networkFirstWithCache(event.request, API_CACHE));
    return;
  }

  // Navigate requests: network-first so new deploys take effect immediately
  if (event.request.mode === 'navigate') {
    event.respondWith(
      fetch(event.request)
        .then((response) => {
          const clone = response.clone();
          caches.open(STATIC_CACHE).then((cache) => cache.put('/index.html', clone));
          return response;
        })
        .catch(() => caches.match('/index.html').then((cached) => cached || new Response('Offline', { status: 503 })))
    );
    return;
  }

  // Static assets: cache-first
  event.respondWith(cacheFirstWithNetwork(event.request, STATIC_CACHE));
});

// Listen for notification messages from the main thread
self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SHOW_NOTIFICATION') {
    const { title, body, tag } = event.data;
    self.registration.showNotification(title, {
      body,
      tag,
      icon: '/icons/icon-192.png',
      badge: '/icons/icon-192.png',
    });
  }
});

async function networkFirstWithCache(request, cacheName, flagFallback = false) {
  try {
    const response = await fetch(request);
    if (flagFallback && !response.ok) throw new Error('Live API request failed');
    if (response.ok) {
      const cache = await caches.open(cacheName);
      // Clone with timestamp header for freshness checks
      const cloned = response.clone();
      const headers = new Headers(cloned.headers);
      headers.set('x-sw-cached-at', String(Date.now()));
      const timestamped = new Response(await cloned.blob(), {
        status: cloned.status,
        statusText: cloned.statusText,
        headers,
      });
      cache.put(request, timestamped);
    }
    return response;
  } catch (e) {
    // Network failed — serve cached with staleness check
    const cached = await caches.match(request);
    if (cached) {
      const cachedAt = parseInt(cached.headers.get('x-sw-cached-at') || '0');
      const ageMs = Date.now() - cachedAt;
      const MAX_STALE = 30 * 60 * 1000; // 30 minutes max stale for API data
      if (flagFallback || (cachedAt > 0 && ageMs > MAX_STALE)) {
        // A live fallback always discloses the failed request; legacy keeps its age threshold.
        const headers = new Headers(cached.headers);
        headers.set('x-sw-stale', 'true');
        if (cachedAt > 0) headers.set('x-sw-age-seconds', String(Math.max(0, Math.round(ageMs / 1000))));
        return new Response(cached.body, { status: cached.status, headers });
      }
      return cached;
    }
    return new Response(JSON.stringify({ error: 'Offline', stale: true }), {
      status: 503,
      headers: { 'Content-Type': 'application/json' },
    });
  }
}

async function cacheFirstWithNetwork(request, cacheName) {
  const cached = await caches.match(request);
  if (cached) return cached;

  try {
    const response = await fetch(request);
    if (response.ok || response.type === 'opaque') {
      const cache = await caches.open(cacheName);
      try { cache.put(request, response.clone()); } catch (_) { /* opaque may fail */ }
    }
    return response;
  } catch (e) {
    return new Response('', { status: 503 });
  }
}
