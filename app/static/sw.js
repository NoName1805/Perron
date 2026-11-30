/* Perron service worker — deliberately boring.
 *
 * What it is for: an installed shortcut must open instantly and survive a flaky
 * mobile connection, so the shell (CSS, JS, icons) is served cache-first.
 *
 * What it deliberately does NOT do: cache HTML. Every page here is somebody's
 * board configuration behind a session cookie, and the server already sends
 * `Cache-Control: no-store` for exactly that reason. A cache-first HTML rule
 * would leak one account's pages to the next person who opens the shortcut on
 * the same phone.
 */

const VERSION = 'perron-v5';  // v5: app.js stamps forms after HTMX swaps
const SHELL = [
  '/static/style.css',
  '/static/app.js',
  '/static/theme.js',
  '/static/htmx.min.js',
  '/static/icons/icon-192.png',
  '/static/offline.html',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(VERSION).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== VERSION).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  // the shell: cache first, refresh in the background
  if (url.pathname.startsWith('/static/')) {
    event.respondWith(
      caches.match(request).then((hit) => {
        const network = fetch(request)
          .then((response) => {
            if (response && response.ok) {
              const copy = response.clone();
              caches.open(VERSION).then((cache) => cache.put(request, copy));
            }
            return response;
          })
          .catch(() => hit);
        return hit || network;
      })
    );
    return;
  }

  // navigation: network only, with an offline card when the network is gone
  if (request.mode === 'navigate') {
    event.respondWith(fetch(request).catch(() => caches.match('/static/offline.html')));
  }
});
