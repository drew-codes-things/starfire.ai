'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SOURCE = fs.readFileSync(path.join(__dirname, '..', '..', 'static', 'sw.js'), 'utf8');
const BUILD = 'build1';
const HOME = 'https://chat.example';
const OFFLINE_PAGE = 'the offline page';

function serverAnswer(overrides = {}) {
  const answer = { ok: true, redirected: false, headers: new Map([['X-Starfire-Build', BUILD]]), ...overrides };
  return { ...answer, clone: () => answer };
}

function startWorker(fetchAnswer) {
  const listeners = {};
  const kept = [];
  const cache = { match: async () => null, put: async request => { kept.push(request.url || request); } };
  const worker = {
    URL, console: { warn() {} }, fetch: fetchAnswer,
    caches: { open: async () => cache, match: async address => (`${address}`.startsWith('/offline.html') ? OFFLINE_PAGE : null) },
    self: { location: new URL(HOME), skipWaiting() {}, addEventListener: (name, listener) => { listeners[name] = listener; } },
  };
  vm.runInNewContext(`const STARFIRE_BUILD = "${BUILD}";\n${SOURCE}`, worker);
  return { listeners, kept };
}

async function ask({ url, method = 'GET', mode = 'no-cors' }, fetchAnswer = async () => serverAnswer()) {
  const { listeners, kept } = startWorker(fetchAnswer);
  const waiting = [];
  let answer = null;
  listeners.fetch({
    request: { url, method, mode },
    respondWith: promise => { answer = promise; },
    waitUntil: promise => { waiting.push(promise); },
  });
  const response = await answer;
  await Promise.all(waiting);
  return { answered: answer !== null, response, kept };
}

const SCRIPT = `${HOME}/app.js?v=${BUILD}`;
const unreachable = async () => { throw new TypeError('no connection'); };

test('a static file of this version is answered and kept', async () => {
  const { answered, kept } = await ask({ url: SCRIPT });
  assert.equal(answered, true);
  assert.deepEqual(kept, [SCRIPT]);
});

test('an answer that was redirected, failed or belongs to another version is passed on but not kept', async () => {
  const wrongAnswers = [{ redirected: true }, { ok: false }, { headers: new Map([['X-Starfire-Build', 'build2']]) }, { headers: new Map() }];
  for (const wrong of wrongAnswers) {
    const { answered, kept } = await ask({ url: SCRIPT }, async () => serverAnswer(wrong));
    assert.equal(answered, true);
    assert.deepEqual(kept, []);
  }
});

test('the offline page is not kept from a redirected answer', async () => {
  const { listeners, kept } = startWorker(async () => serverAnswer({ redirected: true }));
  let installed = null;
  listeners.install({ waitUntil: promise => { installed = promise; } });
  await assert.rejects(installed, /not from this version/);
  assert.deepEqual(kept, []);
});

test('files of other sites, other versions and no version are left to the browser', async () => {
  for (const url of [`https://news.example/app.js?v=${BUILD}`, `${HOME}/app.js?v=build2`, `${HOME}/app.js`]) {
    assert.equal((await ask({ url })).answered, false, url);
  }
});

test('requests that change something are left to the browser', async () => {
  for (const method of ['POST', 'PUT', 'DELETE', 'HEAD']) {
    assert.equal((await ask({ url: SCRIPT, method })).answered, false, method);
    assert.equal((await ask({ url: `${HOME}/`, method, mode: 'navigate' })).answered, false, method);
  }
});

test('the pages of starfire open the offline page without a connection', async () => {
  for (const page of ['/', '/index.html', '/arty-cli.html', '/?chat=1']) {
    assert.equal((await ask({ url: HOME + page, mode: 'navigate' }, unreachable)).response, OFFLINE_PAGE, page);
  }
});

test('downloads, files and pages of other sites are never answered with the offline page', async () => {
  for (const url of [`${HOME}/api/backup`, `${HOME}/arty-files/report.html`, `${HOME}/assets/logo.svg`, 'https://news.example/']) {
    assert.equal((await ask({ url, mode: 'navigate' }, unreachable)).answered, false, url);
  }
});
