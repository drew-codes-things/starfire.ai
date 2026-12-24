'use strict';

const KEPT_PREFIX = 'starfire-';
const KEPT_FILES = KEPT_PREFIX + STARFIRE_BUILD;
const BUILD_HEADER = 'X-Starfire-Build';
const OFFLINE_PAGE = '/offline.html';
const OFFLINE_FILES = [OFFLINE_PAGE, '/style.css', '/vendor/fonts.css', '/assets/logo.svg'];
const PAGE_PATH = /^\/(?:[\w-]+\.html)?$/;

function versioned(path) {
  return `${path}?v=${STARFIRE_BUILD}`;
}

function isStaticFileOfThisBuild(url) {
  return url.origin === self.location.origin && url.search === `?v=${STARFIRE_BUILD}`;
}

function isFromThisBuild(response) {
  return response.ok && !response.redirected && response.headers.get(BUILD_HEADER) === STARFIRE_BUILD;
}

async function keepOfflineFiles() {
  const kept = await caches.open(KEPT_FILES);
  await Promise.all(OFFLINE_FILES.map(versioned).map(async address => {
    if (await kept.match(address)) return;
    const response = await fetch(address, { cache: 'no-cache' });
    if (!isFromThisBuild(response)) throw new Error(`${address} is not from this version of starfire`);
    await kept.put(address, response);
  }));
}

async function forgetOtherVersions() {
  const names = await caches.keys();
  await Promise.all(names.filter(name => name.startsWith(KEPT_PREFIX) && name !== KEPT_FILES).map(name => caches.delete(name)));
}

async function openPage(event) {
  try {
    const response = await fetch(event.request);
    event.waitUntil(keepOfflineFiles().catch(error => console.warn('the offline page could not be kept', error)));
    return response;
  } catch (error) {
    const offline = await caches.match(versioned(OFFLINE_PAGE), { cacheName: KEPT_FILES });
    if (offline) return offline;
    throw error;
  }
}

async function openStaticFile(event) {
  const kept = await caches.match(event.request, { cacheName: KEPT_FILES });
  if (kept) return kept;
  const response = await fetch(event.request);
  if (isFromThisBuild(response)) {
    const copy = response.clone();
    event.waitUntil(caches.open(KEPT_FILES).then(cache => cache.put(event.request, copy)));
  }
  return response;
}

self.addEventListener('install', event => {
  self.skipWaiting();
  event.waitUntil(keepOfflineFiles());
});

self.addEventListener('activate', event => {
  event.waitUntil(forgetOtherVersions().then(() => self.clients.claim()));
});

self.addEventListener('fetch', event => {
  const { request } = event;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (request.mode === 'navigate') {
    if (url.origin === self.location.origin && PAGE_PATH.test(url.pathname)) event.respondWith(openPage(event));
  } else if (isStaticFileOfThisBuild(url)) {
    event.respondWith(openStaticFile(event));
  }
});
