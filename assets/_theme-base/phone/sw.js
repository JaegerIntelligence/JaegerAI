// Keeps Maeve's page itself on the phone so it opens fast. Chats, pictures and music always come fresh from the PC.
const SHELL = "maeve-shell-v1";
const FILES = ["/", "/app.css", "/app.js", "/core.png", "/icon-192.png", "/manifest.webmanifest"];
self.addEventListener("install", (e) => { e.waitUntil(caches.open(SHELL).then((c) => c.addAll(FILES)).then(() => self.skipWaiting())); });
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== SHELL).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || !FILES.includes(url.pathname)) return;
  e.respondWith(fetch(e.request).then((answer) => {
    const copy = answer.clone(); caches.open(SHELL).then((c) => c.put(e.request, copy)); return answer;
  }).catch(() => caches.match(e.request)));
});
