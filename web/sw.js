// Phone Remote service worker: makes the app installable and lets it open
// instantly (and offline). The page itself is fetched fresh when online so
// updates arrive on the next launch; libraries and icons come from the cache.
const CACHE = 'phone-remote-v17';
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
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin) return;
  const path = url.pathname;
  if (path.startsWith('/download/')) return; // the laptop app zip: always the latest, never cached here
  // Pages: network first (fresh code), cache when offline. The remote and Drop are separate pages.
  if (req.mode === 'navigate') {
    const page = path.startsWith('/drop') ? '/drop/' : '/';
    e.respondWith(
      fetch(req)
        .then(res => { if (res.ok) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(page, copy)); } return res; })
        .catch(() => caches.match(page))
    );
    return;
  }
  // Libraries (version in the name) and icons: cache first, and keep what was fetched
  if (path.startsWith('/vendor/') || path.startsWith('/icons/')) {
    e.respondWith(caches.match(req).then(hit => hit || fetch(req).then(res => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(req, copy)); }
      return res;
    })));
    return;
  }
  // Everything else is the apps' own code, which changes without a new name: network first
  e.respondWith(
    fetch(req)
      .then(res => { if (res.ok) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(req, copy)); } return res; })
      .catch(() => caches.match(req))
  );
});

// ---- Drop notifications: "Chirag wants to send you 3 files" (sent by /api/ping) ----
// The push only carries the sender's Drop id and a count; the name comes from this device's own friends list.
function friendName(id) {
  return new Promise(res => {
    try {
      const r = indexedDB.open('pr-drop', 1);
      r.onupgradeneeded = () => r.result.createObjectStore('kv');
      r.onerror = () => res('');
      r.onsuccess = () => {
        try {
          const g = r.result.transaction('kv').objectStore('kv').get('friends');
          g.onsuccess = () => { const f = (g.result || {})[id]; res(f && f.name ? String(f.name) : ''); };
          g.onerror = () => res('');
        } catch (e) { res(''); }
      };
    } catch (e) { res(''); }
  });
}

self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (err) {}
  e.waitUntil((async () => {
    const name = (await friendName(d.from)) || 'A friend';
    const what = d.count ? `${d.count} ${d.count === 1 ? 'file' : 'files'}` : 'files';
    const body = d.from === 'test' ? 'Notifications work. Friends can now ping this device.'
      : `${name} wants to send you ${what}. Tap to open Drop.`;
    await self.registration.showNotification('Drop', {
      body, tag: 'drop-' + (d.from || 'x'), renotify: true,
      icon: '/icons/icon-192.png', badge: '/icons/favicon-32.png', data: { url: '/drop/' },
    });
  })());
});

self.addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(list => {
    const open = list.find(c => new URL(c.url).pathname.startsWith('/drop'));
    return open ? open.focus() : self.clients.openWindow('/drop/');
  }));
});
