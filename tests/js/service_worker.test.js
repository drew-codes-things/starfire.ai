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

function madeUpClock() {
  const timers = new Map();
  let now = 0;
  let nextId = 0;
  return {
    timers,
    setTimeout: (run, delay) => { nextId += 1; timers.set(nextId, { run, at: now + delay }); return nextId; },
    clearTimeout: id => { timers.delete(id); },
    async pass(milliseconds) {
      now += milliseconds;
      for (const [id, timer] of [...timers]) {
        if (timer.at <= now) { timers.delete(id); timer.run(); }
      }
      await new Promise(resolve => setImmediate(resolve));
    },
  };
}

function startWorker(fetchAnswer, { clock = madeUpClock(), readKeptPage = async () => OFFLINE_PAGE } = {}) {
  const listeners = {};
  const kept = [];
  const cache = { match: async () => null, put: async request => { kept.push(request.url || request); } };
  const worker = {
    URL, console: { warn() {} }, fetch: fetchAnswer, setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout,
    caches: { open: async () => cache, match: async address => (`${address}`.startsWith('/offline.html') ? readKeptPage() : null) },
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

function startSlowServer(keptPage) {
  const clock = madeUpClock();
  const requests = [];
  const { listeners, kept } = startWorker((...given) => new Promise((answer, fail) => { requests.push({ given, answer, fail }); }),
    { clock, ...keptPage });
  function open(referrer = '', isReloadNavigation = false) {
    const page = { clock, kept, shown: undefined, failure: undefined, waiting: [] };
    listeners.fetch({
      request: { url: `${HOME}/`, method: 'GET', mode: 'navigate', referrer, isReloadNavigation },
      respondWith: promise => { promise.then(shown => { page.shown = shown; }, failure => { page.failure = failure; }); },
      waitUntil: promise => { page.waiting.push(promise); },
    });
    page.server = requests.at(-1);
    return page;
  }
  return { clock, requests, open };
}

function openSlowPage(keptPage) {
  return startSlowServer(keptPage).open();
}

const noKeptPage = { readKeptPage: async () => undefined };

test('a page the server never answers opens the offline page after 8 seconds', async () => {
  const page = openSlowPage();
  await page.clock.pass(7999);
  assert.equal(page.shown, undefined);
  await page.clock.pass(1);
  assert.equal(page.shown, OFFLINE_PAGE);
});

test('an answer that begins in time is passed on whole, however long it then takes', async () => {
  const page = openSlowPage();
  const answer = serverAnswer();
  await page.clock.pass(7999);
  page.server.answer(answer);
  await page.clock.pass(0);
  assert.equal(page.shown, answer);
  assert.equal(page.clock.timers.size, 0);
  assert.equal(page.server.given[1], undefined);
  assert.equal(page.waiting.length, 1);
});

test('an answer or a failure after the offline page is shown changes nothing and keeps nothing', async () => {
  for (const settle of [server => server.answer(serverAnswer()), server => server.fail(new TypeError('gave up'))]) {
    const page = openSlowPage();
    await page.clock.pass(8000);
    settle(page.server);
    await page.clock.pass(0);
    assert.equal(page.shown, OFFLINE_PAGE);
    assert.equal(page.failure, undefined);
    assert.deepEqual(page.kept, []);
    assert.deepEqual(page.waiting, []);
  }
});

test('without a kept offline page, or one that cannot be read, a late answer is still waited for', async () => {
  const unreadable = { readKeptPage: async () => { throw new Error('the store is broken'); } };
  for (const keptPage of [noKeptPage, unreadable]) {
    const page = openSlowPage(keptPage);
    await page.clock.pass(60000);
    assert.equal(page.shown, undefined);
    assert.equal(page.failure, undefined);
    const answer = serverAnswer();
    page.server.answer(answer);
    await page.clock.pass(0);
    assert.equal(page.shown, answer);
  }
});

test('without a kept offline page a late failure is passed on to the browser', async () => {
  const page = openSlowPage(noKeptPage);
  await page.clock.pass(60000);
  const failure = new TypeError('gave up');
  page.server.fail(failure);
  await page.clock.pass(0);
  assert.equal(page.failure, failure);
});

test('while a page is still unanswered, the next one is asked for past the browser cache', async () => {
  for (const settle of [request => request.answer(serverAnswer()), request => request.fail(new TypeError('gave up'))]) {
    const server = startSlowServer();
    const first = server.open();
    await server.clock.pass(8000);
    const tryAgain = server.open();
    assert.equal(tryAgain.server.given[1].cache, 'no-store');
    tryAgain.server.answer(serverAnswer());
    await server.clock.pass(0);
    settle(first.server);
    await server.clock.pass(0);
    assert.equal(server.open().server.given[1], undefined);
  }
});

test('a press on "Try again" waits for a server that always needs longer than 8 seconds', async () => {
  const server = startSlowServer();
  const first = server.open();
  await server.clock.pass(8000);
  assert.equal(first.shown, OFFLINE_PAGE);
  const tryAgain = server.open(`${HOME}/`);
  await server.clock.pass(60000);
  assert.equal(tryAgain.shown, undefined);
  const answer = serverAnswer();
  tryAgain.server.answer(answer);
  await server.clock.pass(0);
  assert.equal(tryAgain.shown, answer);
});

test('a press on "Try again" opens the offline page again when the server cannot be reached', async () => {
  const server = startSlowServer();
  server.open();
  await server.clock.pass(8000);
  const tryAgain = server.open(`${HOME}/`);
  tryAgain.server.fail(new TypeError('gave up'));
  await server.clock.pass(0);
  assert.equal(tryAgain.shown, OFFLINE_PAGE);
});

test('a page opened anew or from another page still gets the offline page after 8 seconds', async () => {
  for (const referrer of ['', `${HOME}/login.html`]) {
    const server = startSlowServer();
    server.open();
    await server.clock.pass(8000);
    const next = server.open(referrer);
    await server.clock.pass(8000);
    assert.equal(next.shown, OFFLINE_PAGE);
  }
});

test('a reload of a page that "Try again" opened is asked for and waited for as the first time', async () => {
  const server = startSlowServer();
  const reload = server.open(`${HOME}/`, true);
  assert.equal(reload.server.given[1]?.referrer, '');
  await server.clock.pass(7999);
  assert.equal(reload.shown, undefined);
  await server.clock.pass(1);
  assert.equal(reload.shown, OFFLINE_PAGE);
});

test('a reload of a page that another page opened is passed on unchanged', () => {
  const reload = startSlowServer().open(`${HOME}/login.html`, true);
  assert.equal(reload.server.given[1], undefined);
});

test('while a press on "Try again" is unanswered, the next one is asked for past the browser cache', async () => {
  const server = startSlowServer();
  server.open(`${HOME}/`);
  assert.equal(server.open(`${HOME}/`).server.given[1].cache, 'no-store');
});
