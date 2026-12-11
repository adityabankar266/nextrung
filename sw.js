// NextRung service worker: lets the site install as an app and show a friendly page when offline.
// Only same-origin files are handled. Supabase, the Supabase script on the CDN and Google Fonts
// always go straight to the network, so data and sign-in are never served from a cache.
// Bump VERSION whenever the list below changes.
const VERSION = 'nextrung-v1';
const SHELL = [
  './',
  'index.html', 'dashboard.html', 'guides.html', 'login.html', 'practice.html',
  'privacy.html', 'terms.html', 'offline.html',
  'css/site.css', 'css/app.css', 'css/theme.css',
  'js/config.js', 'js/core.js',
  'favicon.svg', 'apple-touch-icon.png', 'manifest.webmanifest',
  'icons/icon-192.png', 'icons/icon-512.png'
];

self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(VERSION)
      .then(cache => cache.addAll(SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k.startsWith('nextrung-') && k !== VERSION).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

// Network first, so people always get the latest pages and settings when online.
// The cached copy is used only when the network fails.
self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  event.respondWith((async () => {
    try {
      const res = await fetch(req);
      if (res.ok && res.type === 'basic') {
        const copy = res.clone();
        caches.open(VERSION).then(cache => cache.put(req, copy)).catch(() => {});
      }
      return res;
    } catch (err) {
      const cached = await caches.match(req, { ignoreSearch: true });
      if (cached) return cached;
      if (req.mode === 'navigate') return caches.match('offline.html');
      throw err;
    }
  })());
});
