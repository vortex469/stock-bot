/* StockLens service worker — app shell only.
 *
 * - /api/* is never intercepted or cached: prices and portfolio data always
 *   come from the network (a cached quote would be a stale quote).
 * - The shell (page, CSS, JS, icons, manifest) is NETWORK-FIRST: a fresh copy
 *   is used whenever the server answers, so a deploy is never hidden behind
 *   an old cached app.js. The cache is only the offline fallback.
 * - Served from /sw.js so its scope is the whole app. Browsers register it
 *   only in a secure context (HTTPS or localhost).
 */
'use strict';
const CACHE = 'stocklens-shell-v1';
const SHELL = ['/', '/static/style.css', '/static/app.js', '/manifest.json',
  '/static/icons/icon-192.png', '/static/icons/icon-512.png'];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).catch(() => {}).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

function isShell(url, request) {
  if (url.origin !== self.location.origin) return false;
  if (url.pathname.startsWith('/api/')) return false;          // never
  return request.mode === 'navigate' || url.pathname.startsWith('/static/') || url.pathname === '/manifest.json';
}

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (!isShell(url, req)) return;                                // browser default
  event.respondWith(
    fetch(req).then((resp) => {
      if (resp && resp.ok && resp.type === 'basic') {
        const copy = resp.clone();
        caches.open(CACHE).then((c) => c.put(req.mode === 'navigate' ? '/' : req, copy)).catch(() => {});
      }
      return resp;
    }).catch(() => caches.match(req.mode === 'navigate' ? '/' : req))
  );
});
