'use strict';

const KEPT_PREFIX = 'starfire-';

async function forgetEverythingAndLeave() {
  const names = await caches.keys();
  await Promise.all(names.filter(name => name.startsWith(KEPT_PREFIX)).map(name => caches.delete(name)));
  await self.registration.unregister();
}

self.addEventListener('install', () => { self.skipWaiting(); });
self.addEventListener('activate', event => { event.waitUntil(forgetEverythingAndLeave()); });
