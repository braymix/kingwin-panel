// Service worker di kingwin-panel: mette in cache solo gli asset statici.
// Le pagine e le API contengono sessione/CSRF: mai in cache, sempre rete (con fallback offline).
// __ASSET_VERSION__ viene sostituito dal server: a ogni nuova versione il file cambia,
// il browser installa il nuovo SW e la vecchia cache viene eliminata.
const VERSION = "__ASSET_VERSION__";
const CACHE = `kingwin-panel-${VERSION}`;
const ASSETS = [
  `/static/app.css?v=${VERSION}`,
  `/static/app.js?v=${VERSION}`,
  `/static/chart.umd.min.js?v=${VERSION}`,
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/static/icons/icon-maskable-512.png",
  "/static/icons/apple-touch-icon.png",
  "/offline",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(ASSETS)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/static/")) {
    event.respondWith(caches.match(req).then((hit) => hit || fetch(req)));
    return;
  }
  if (req.mode === "navigate") {
    event.respondWith(fetch(req).catch(() => caches.match("/offline")));
  }
  // /api/* e parziali: default di rete (no cache).
});
