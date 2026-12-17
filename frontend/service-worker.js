const cacheName = 'finmate-v5-shell-' + BUILD.version;
const resources = new Set(['/', '/manifest.json', '/icon-192.png', '/icon-512.png', ...BUILD.assets]);
const routes = new Set(['/', '/lich-su', '/xu-huong', '/thu-nhap', '/ngan-sach', '/thong-bao', '/cai-dat']);

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(cacheName).then((cache) => (
    cache.addAll([...resources].map((path) => new Request(path, { cache: 'reload' })))
  )));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys().then((names) => Promise.all(names
    .filter((name) => name.startsWith('finmate-v5-shell-') && name !== cacheName)
    .map((name) => caches.delete(name)))).then(() => self.clients.claim()));
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin || request.method !== 'GET' || url.search) return;
  const page = request.mode === 'navigate'
    && (routes.has(url.pathname) || /^\/jobs\/[0-9a-f-]{36}$/.test(url.pathname));
  if (page || resources.has(url.pathname)) {
    event.respondWith(caches.open(cacheName).then(async (cache) => (
      await cache.match(page ? '/' : url.pathname, { ignoreVary: true }) || fetch(request)
    )));
  }
});
