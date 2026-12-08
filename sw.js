// Pulse service worker: makes the app installable and opens instantly, even offline.
// Network-first for the page and feed.json (so you always get the newest when online),
// cache-first for icons. Third-party feeds and images are never cached here.
const VERSION = "pulse-v2";
const SHELL = ["./", "index.html", "manifest.webmanifest", "icons/icon-192.png", "icons/icon-512.png", "icons/icon-180.png", "icons/icon.svg"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(VERSION).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil(
    caches.keys().then(keys => Promise.all(keys.filter(k => k !== VERSION).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;   // leave feeds/images alone

  if (url.pathname.includes("/icons/")) {
    e.respondWith(caches.match(e.request).then(r => r || fetch(e.request)));
    return;
  }
  // page + snapshot: network first, fall back to the last copy
  e.respondWith(
    fetch(e.request).then(res => {
      if (res.ok) {
        const copy = res.clone();
        const key = url.pathname.endsWith("feed.json") ? "feed.json" : e.request;
        caches.open(VERSION).then(c => c.put(key, copy));
      }
      return res;
    }).catch(async () =>
      (await caches.match(url.pathname.endsWith("feed.json") ? "feed.json" : e.request, { ignoreSearch: true })) ||
      (await caches.match("index.html"))
    )
  );
});
