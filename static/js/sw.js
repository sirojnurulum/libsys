// Service worker PWA LibSys: hanya meng-cache konten publik yang aman untuk offline.
const CACHE_NAME = "libsys-public-v6";
const OFFLINE_URL = "/offline/";
const PRECACHE_URLS = [
  "/offline/",
  "/manifest.webmanifest",
  "/static/css/app.css",
  "/static/js/app.js",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
];
// Prefix privat yang tidak boleh pernah di-cache atau di-intercept fallback offline.
const PRIVATE_PREFIXES = [
  "/staf/",
  "/admin/",
  "/api/",
  "/akun/",
  "/masuk/",
  "/keluar/",
  "/ebook/",
  "/private-media/",
];
// Allowlist path publik yang boleh ditangani service worker.
const PUBLIC_PATTERNS = [
  /^\/offline\/?$/,
  /^\/katalog\/?$/,
  /^\/katalog\/[0-9]+\/?$/,
  /^\/manifest\.webmanifest$/,
  /^\/static\//,
];

function normalizedPath(url) {
  try {
    return decodeURIComponent(url.pathname);
  } catch (error) {
    return null;
  }
}

function isPrivatePath(path) {
  return PRIVATE_PREFIXES.some(function (prefix) {
    return path === prefix.slice(0, -1) || path.startsWith(prefix);
  });
}

function isAllowedPath(path) {
  if (!path || isPrivatePath(path)) return false;
  return PUBLIC_PATTERNS.some(function (pattern) {
    return pattern.test(path);
  });
}

function canCacheResponse(response) {
  if (!response || !response.ok || response.status !== 200) return false;
  if (response.type && response.type !== "basic") return false;
  if (response.redirected) return false;
  const finalUrl = new URL(response.url || "/", self.location.origin);
  if (finalUrl.origin !== self.location.origin) return false;
  const finalPath = normalizedPath(finalUrl);
  if (!isAllowedPath(finalPath)) return false;
  if (finalUrl.search) return false;
  const headers = response.headers;
  const cacheControl =
    headers && typeof headers.get === "function"
      ? String(headers.get("Cache-Control") || "").toLowerCase()
      : "";
  if (cacheControl.includes("private") || cacheControl.includes("no-store")) {
    return false;
  }
  return true;
}

function cacheResponse(event, request, response) {
  if (!canCacheResponse(response)) return;
  const copy = response.clone();
  const write = caches
    .open(CACHE_NAME)
    .then(function (cache) {
      return cache.put(request, copy);
    })
    .catch(function () {});
  if (event && typeof event.waitUntil === "function") {
    event.waitUntil(write);
  }
  return write;
}

self.addEventListener("install", function (event) {
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then(function (cache) {
        return Promise.all(
          PRECACHE_URLS.map(function (url) {
            return fetch(url, { credentials: "omit", cache: "reload" })
              .then(function (response) {
                if (response && response.ok) return cache.put(url, response);
                return null;
              })
              .catch(function () {
                return null;
              });
          })
        );
      })
      .then(function () {
        return self.skipWaiting();
      })
  );
});

self.addEventListener("activate", function (event) {
  event.waitUntil(
    caches
      .keys()
      .then(function (keys) {
        return Promise.all(
          keys
            .filter(function (key) {
              return key.startsWith("libsys-public-") && key !== CACHE_NAME;
            })
            .map(function (key) {
              return caches.delete(key);
            })
        );
      })
      .then(function () {
        return self.clients.claim();
      })
  );
});

self.addEventListener("fetch", function (event) {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  const path = normalizedPath(url);
  if (!isAllowedPath(path)) return;

  if (request.mode === "navigate") {
    event.respondWith(
      (async function () {
        try {
          const response = await fetch(request);
          cacheResponse(event, request, response);
          return response;
        } catch (error) {
          const cached = await caches.match(request);
          if (cached) return cached;
          const offline = await caches.match(OFFLINE_URL);
          if (offline) return offline;
          return new Response("Anda sedang offline.", {
            status: 503,
            headers: { "Content-Type": "text/plain; charset=utf-8" },
          });
        }
      })()
    );
    return;
  }

  event.respondWith(
    (async function () {
      const cached = await caches.match(request);
      if (cached) {
        const refresh = fetch(request)
          .then(async function (response) {
            if (canCacheResponse(response) && !url.search) {
              const cache = await caches.open(CACHE_NAME);
              await cache.put(request, response.clone());
            }
            return response;
          })
          .catch(function () {
            return null;
          });
        if (typeof event.waitUntil === "function") event.waitUntil(refresh);
        return cached;
      }
      try {
        const response = await fetch(request);
        if (canCacheResponse(response) && !url.search) {
          const copy = response.clone();
          const write = caches.open(CACHE_NAME).then(function (cache) {
            return cache.put(request, copy);
          });
          if (typeof event.waitUntil === "function") event.waitUntil(write);
        }
        return response;
      } catch (error) {
        return new Response("", { status: 503 });
      }
    })()
  );
});
