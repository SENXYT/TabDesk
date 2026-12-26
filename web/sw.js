// Hält die Oberfläche bereit, auch wenn der Server gerade nicht läuft.
// Immer zuerst der Server, damit Aktualisierungen sofort ankommen.
const CACHE = 'tabdesk-oberflaeche';
const CORE = [
  './', 'manifest.webmanifest', 'css/style.css', 'vendor/xterm/xterm.css', 'icons/icon-192.png',
  ...['lagune', 'abendrot', 'nordlicht', 'graphit'].map((n) => `wallpaper/${n}.svg`),
  ...['main', 'config', 'api', 'ui', 'icons', 'wm', 'files', 'picker', 'viewer', 'apps', 'runs', 'programs', 'desktop', 'downloads', 'editor', 'care', 'format', 'windows'].map((n) => `js/${n}.js`),
];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(CORE)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});
self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'GET' || url.origin !== location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/media/')) return;
  event.respondWith((async () => {
    const cache = await caches.open(CACHE);
    try {
      const response = await fetch(event.request);
      if (response.ok) event.waitUntil(cache.put(event.request, response.clone()));
      return response;
    } catch (error) {
      const saved = await cache.match(event.request, { ignoreSearch: true });
      if (saved) return saved;
      throw error;
    }
  })());
});
