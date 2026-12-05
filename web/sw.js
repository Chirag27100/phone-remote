// Phone Remote service worker: makes the app installable and lets it open
// instantly (and offline). The page itself is fetched fresh when online so
// updates arrive on the next launch; libraries and icons come from the cache.
const CACHE = 'phone-remote-v15';
const KEEP = [CACHE, 'pr-art'];  // pr-art: Now playing covers, managed by the page
const SHELL = [
  '/',
  '/style.css',
  '/theme-boot.js',
  '/app.js',
  '/manifest.webmanifest',
  '/icons/icon-192.png',
  '/icons/icon-512.png',
  '/icons/apple-touch-icon.png',
  '/vendor/mqtt-lite-1.0.js',
  '/vendor/qrcode-1.4.4.min.js',
  // the QR scanner library (jsQR) is cached the first time the scanner is opened
];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => !KEEP.includes(k)).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET' || new URL(req.url).origin !== location.origin) return;
  // The page: network first (fresh code), cache when offline
  if (req.mode === 'navigate') {
    e.respondWith(
      fetch(req)
        .then(res => { const copy = res.clone(); caches.open(CACHE).then(c => c.put('/', copy)); return res; })
        .catch(() => caches.match('/'))
    );
    return;
  }
  // The app's own files change without a new name: network first, cache when offline
  const path = new URL(req.url).pathname;
  if (['/app.js', '/style.css', '/theme-boot.js'].includes(path)) {
    e.respondWith(
      fetch(req)
        .then(res => { if (res.ok) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(req, copy)); } return res; })
        .catch(() => caches.match(req))
    );
    return;
  }
  // Libraries (versioned names) and icons: cache first, and keep what was fetched
  e.respondWith(caches.match(req).then(hit => hit || fetch(req).then(res => {
    if (res.ok) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(req, copy)); }
    return res;
  })));
});
