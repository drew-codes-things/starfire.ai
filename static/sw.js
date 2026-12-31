'use strict';

const KEPT_PREFIX = 'starfire-';
const KEPT_FILES = KEPT_PREFIX + STARFIRE_BUILD;
const BUILD_HEADER = 'X-Starfire-Build';
const OFFLINE_PAGE = '/offline.html';
const OFFLINE_FILES = [OFFLINE_PAGE, '/style.css', '/vendor/fonts.css', '/assets/logo.svg'];
const PAGE_WAIT_MILLISECONDS = 8000;
const PAGE_PATH = /^\/(?:[\w-]+\.html)?$/;

let unansweredPages = 0;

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

function keptOfflinePage() {
  return caches.match(versioned(OFFLINE_PAGE), { cacheName: KEPT_FILES });
}

async function offlinePageIfAnswerIsLate(answer) {
  let timer;
  const wait = new Promise(resolve => { timer = setTimeout(resolve, PAGE_WAIT_MILLISECONDS); });
  const late = wait.then(keptOfflinePage).catch(error => console.warn('the offline page could not be read', error));
  try {
    return await Promise.race([answer.then(() => undefined), late]);
  } finally {
    clearTimeout(timer);
  }
}

function countAsUnanswered(answer) {
  const forget = () => { unansweredPages -= 1; };
  unansweredPages += 1;
  answer.then(forget, forget);
}

function isTryAgain({ referrer, url, isReloadNavigation }) {
  return referrer === url && !isReloadNavigation;
}

function isReloadAfterTryAgain({ referrer, url, isReloadNavigation }) {
  return referrer === url && isReloadNavigation;
}

function changesTo(request) {
  const changes = {};
  if (unansweredPages) changes.cache = 'no-store';
  if (isReloadAfterTryAgain(request)) changes.referrer = '';
  return Object.keys(changes).length ? changes : undefined;
}

async function openPage(event) {
  try {
    const answer = fetch(event.request, changesTo(event.request));
    if (isTryAgain(event.request)) {
      countAsUnanswered(answer);
    } else {
      const lateOffline = await offlinePageIfAnswerIsLate(answer);
      if (lateOffline) {
        countAsUnanswered(answer);
        return lateOffline;
      }
    }
    const response = await answer;
    event.waitUntil(keepOfflineFiles().catch(error => console.warn('the offline page could not be kept', error)));
    return response;
  } catch (error) {
    const offline = await keptOfflinePage();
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
