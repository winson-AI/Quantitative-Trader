// The cache contains the app shell only. Never store quotes or intercept provider requests.
const prefix = 'quantflow-pocket-' + self.registration.scope + '-';
const version = prefix + '31f1af3bb1587a05';
const files = ['index.html', 'mark-192.png', 'mark-512.png', 'app.webmanifest'];
const urls = files.map(file => new URL(file, self.registration.scope).href);
self.addEventListener('install', event => {
  event.waitUntil(caches.open(version).then(cache => cache.addAll(urls)));
});
self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(
    keys.filter(key => key.startsWith(prefix) && key !== version).map(key => caches.delete(key))
  )).then(() => self.clients.claim()));
});
self.addEventListener('fetch', event => {
  if (event.request.method !== 'GET') return;
  const url = event.request.url === self.registration.scope ? urls[0] : event.request.url;
  if (!urls.includes(url)) return;
  event.respondWith(caches.open(version).then(cache => cache.match(url))
    .then(hit => hit || fetch(event.request)));
});
