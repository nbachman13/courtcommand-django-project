{% load static %}// CourtCommand service worker.
// Pages: network first, falling back to the last copy you viewed (so your schedule works with bad courtside signal).
// Static files and CDN scripts: served from cache, refreshed in the background.
const VERSION = "cc-v1";
const SHELL = ["{% url 'offline' %}", "{% static 'core/app.js' %}", "{% static 'core/icons/icon-192.png' %}"];
const PAGE_CACHE = VERSION + "-pages";
const ASSET_CACHE = VERSION + "-assets";

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(ASSET_CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => !k.startsWith(VERSION)).map((k) => caches.delete(k)))).then(() => self.clients.claim())
  );
});

function cacheablePage(url) {
  // Only public, read-mostly pages. Admin pages are never stored on the device.
  return url.origin === self.location.origin && (url.pathname === "/" || url.pathname.startsWith("/play/") || url.pathname.startsWith("/watch/") || url.pathname.startsWith("/card/"));
}

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);

  if (req.mode === "navigate") {
    e.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok && cacheablePage(url)) {
            const copy = res.clone();
            caches.open(PAGE_CACHE).then((c) => c.put(req, copy));
          }
          return res;
        })
        .catch(async () => (await caches.match(req)) || (await caches.match("{% url 'offline' %}")))
    );
    return;
  }

  const isAsset = url.pathname.startsWith("{% get_static_prefix %}") ||
    ["cdn.tailwindcss.com", "cdn.jsdelivr.net", "fonts.googleapis.com", "fonts.gstatic.com"].includes(url.hostname);
  if (isAsset) {
    e.respondWith(
      caches.open(ASSET_CACHE).then(async (c) => {
        const hit = await c.match(req);
        const fresh = fetch(req).then((res) => { if (res.ok || res.type === "opaque") c.put(req, res.clone()); return res; }).catch(() => hit);
        return hit || fresh;
      })
    );
  }
});
