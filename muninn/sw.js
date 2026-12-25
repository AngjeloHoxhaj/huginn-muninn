// App-shell cache only. /api and /ws are never cached.
const CACHE = "muninn-shell-v6";
const SHELL = ["./", "index.html", "app.js", "common.js", "pairlink.js", "trackpad.js", "device.js", "media.js", "termkeys.js", "terminal.js", "sha256.js", "style.css", "vendor/xterm.js", "vendor/xterm.css", "vendor/addon-fit.js", "vendor/doto-700.woff2", "manifest.webmanifest", "icon-192.png", "icon-512.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/") || url.pathname.startsWith("/ui/")) return;
  e.respondWith(
    caches.open(CACHE).then(async (cache) => {
      const cached = await cache.match(e.request);
      const network = fetch(e.request).then((r) => { if (r.ok) cache.put(e.request, r.clone()); return r; }).catch(() => cached);
      return cached || network;   // stale-while-revalidate
    })
  );
});
