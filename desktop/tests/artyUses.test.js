const test = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const vm = require('node:vm');
const { createArtyUses } = require('../src/artyUses');
const { createArtySign, SIGN_CHANNELS } = require('../src/artySign');
const { until } = require('./fixtures/artyRig');

const PAGES = path.join(__dirname, '..', 'pages');
const SIGN_URL = pathToFileURL(path.join(PAGES, 'arty-sign.html')).href;
const QUICK = { askEveryMs: 20, unseenMs: 60, firstSeenMs: 60 };

function build({ isRunning = true, showSign = async () => {}, ...options } = {}) {
  const events = [];
  const uses = createArtyUses({
    send: (message) => { if (isRunning) events.push(message); return isRunning; },
    sign: { show: async (list) => { events.push(`sign ${list.map(({ use }) => use)}`); await showSign(); }, hide: () => events.push('sign gone') },
    endProgram: () => { events.push('ended'); uses.programGone(); }, ...options,
  });
  return { uses, events };
}

test('the sign is up before the program is told, and stays until the program says it stopped', async () => {
  const { uses, events } = build();
  assert.deepEqual(await uses.allow('listen', 'until-stopped'), { ok: true });
  assert.deepEqual(events, ['sign listen', { type: 'allow', use: 'listen', mode: 'until-stopped', id: 1 }]);
  uses.stop('listen');
  assert.deepEqual(events.slice(2), [{ type: 'stop', use: 'listen', id: 1 }]);
  assert.equal(uses.list().length, 1);
  uses.handleMessage({ type: 'stopped', use: 'listen', id: 1 });
  assert.deepEqual(uses.list(), []);
  assert.equal(events.at(-1), 'sign gone');
});

test('one use ends when the program has used it, and a used message does not end an open one', async () => {
  const { uses } = build();
  await uses.allow('look', 'once');
  await uses.allow('listen', 'until-stopped');
  uses.handleMessage({ type: 'used', use: 'look', id: 9 });
  uses.handleMessage({ type: 'used', use: 'listen', id: 2 });
  assert.deepEqual(uses.list().map(({ use }) => use), ['look', 'listen']);
  uses.handleMessage({ type: 'used', use: 'look', id: 1 });
  assert.deepEqual(uses.list().map(({ use }) => use), ['listen']);
  uses.stopAll();
  uses.programGone();
});

test('one use ends by itself after its time', async () => {
  const { uses, events } = build({ oneUseMs: 20 });
  await uses.allow('look', 'once');
  await until(() => events.some(({ type }) => type === 'stop'), 'it is stopped');
  uses.programGone();
});

test('a program that does not stop when told is ended', async () => {
  const { uses, events } = build({ stopMs: 20 });
  await uses.allow('press', 'until-stopped');
  uses.stop('press');
  await until(() => events.includes('ended'), 'it is ended');
  assert.deepEqual(uses.list(), []);
});

test('a stop while the program is already ending keeps the sign until it has gone', async () => {
  let isEnding = false;
  const events = [];
  const uses = createArtyUses({
    send: () => !isEnding, sign: { show: async () => {}, hide: () => events.push('sign gone') }, endProgram: () => events.push('ended'),
  });
  await uses.allow('listen', 'until-stopped');
  isEnding = true;
  uses.stop('listen');
  uses.stop('listen');
  assert.deepEqual(events, ['ended']);
  assert.deepEqual(uses.list().map(({ use }) => use), ['listen']);
  uses.programGone();
  assert.deepEqual(events, ['ended', 'sign gone']);
  assert.deepEqual(uses.list(), []);
});

test('with no sign, no program or an unknown use nothing is allowed', async () => {
  const signless = build({ showSign: async () => { throw new Error('no window'); } });
  assert.equal((await signless.uses.allow('listen', 'once')).ok, false);
  const stopped = build({ isRunning: false });
  assert.equal((await stopped.uses.allow('listen', 'once')).ok, false);
  const { uses, events } = build();
  for (const [use, mode] of [['type', 'once'], ['constructor', 'once'], ['listen', 'forever'], [undefined, undefined]]) assert.equal((await uses.allow(use, mode)).ok, false);
  assert.deepEqual([...signless.events, ...stopped.events, ...events].filter((event) => typeof event === 'object'), []);
  assert.deepEqual([...signless.uses.list(), ...stopped.uses.list(), ...uses.list()], []);
});

test('a stop that comes while the sign opens wins', async () => {
  let open;
  const { uses, events } = build({ showSign: () => new Promise((resolve) => { open = resolve; }) });
  const allowed = uses.allow('listen', 'until-stopped');
  uses.stopAll();
  open();
  assert.equal((await allowed).ok, false);
  assert.equal(events.some(({ type }) => type === 'allow'), false);
});

const openSigns = [];

test.afterEach(() => openSigns.splice(0).forEach((sign) => sign.hide()));

function buildSign(timings = {}) {
  const handlers = new Map();
  const windows = [];
  let stops = 0;
  class FakeWindow {
    constructor(options) {
      Object.assign(this, { options, listeners: {}, isAnswering: true, stuckWhile: [], isShown: false, isGone: false, bounds: { x: options.x, y: options.y, width: options.width, height: options.height } });
      this.webContents = { on: (name, handler) => { this.listeners[name] = handler; }, setWindowOpenHandler() {}, send: (channel) => { if (channel === SIGN_CHANNELS.ask) this.answer(); } };
      windows.push(this);
    }
    on(name, handler) { this.listeners[name] = handler; }
    setAlwaysOnTop(isOnTop) { this.isOnTop = isOnTop; }
    setVisibleOnAllWorkspaces(isOnAll) { if (isOnAll) this.stuckWhile.push(this.isShown ? 'shown' : 'hidden'); }
    answer() {
      if (this.isAnswering) Promise.resolve().then(() => handlers.get(SIGN_CHANNELS.seen)({ sender: this.webContents, senderFrame: { url: SIGN_URL, parent: null } })).catch(() => {});
    }
    async loadFile(file) { this.file = file; }
    isVisible() { return this.isShown; }
    isDestroyed() { return this.isGone; }
    getBounds() { return this.bounds; }
    setBounds(bounds) { this.moveTo(bounds); }
    moveTo(place) { this.bounds = { ...this.bounds, ...place }; this.listeners.move(); }
    showInactive() { this.isShown = true; }
    destroy() { this.isGone = true; this.listeners.closed(); }
  }
  const area = { x: 0, y: 0, width: 1000, height: 800 };
  const displays = [{ bounds: area }];
  const screen = Object.assign(new EventEmitter(), { displays, getAllDisplays: () => displays, getPrimaryDisplay: () => ({ workArea: area }) });
  const electron = { BrowserWindow: FakeWindow, ipcMain: { handle: (name, handler) => handlers.set(name, handler) }, screen };
  const sign = createArtySign({ electron, pagesDir: PAGES, preloadPath: '/app/preload-sign.js', iconPath: '', onStop: () => { stops += 1; }, ...timings });
  sign.register();
  openSigns.push(sign);
  return { sign, windows, screen, handlers, stops: () => stops };
}

test('the sign is one window on top that is seen, without taking the keyboard', async () => {
  const { sign, windows } = buildSign();
  await Promise.all([sign.show([{ use: 'listen' }]), sign.show([{ use: 'listen' }, { use: 'look' }])]);
  assert.equal(windows.length, 1);
  assert.deepEqual([windows[0].isShown, windows[0].isOnTop, windows[0].options.minimizable, windows[0].options.webPreferences.sandbox], [true, true, false, true]);
  assert.equal(windows[0].file, path.join(PAGES, 'arty-sign.html'));
});

test('a sign that is closed, hidden, minimised, stuck or crashes stops every use; taking it away does not', async () => {
  for (const event of ['closed', 'hide', 'minimize', 'unresponsive', 'render-process-gone']) {
    const { sign, windows, stops } = buildSign();
    await sign.show([]);
    windows[0].listeners[event]();
    assert.equal(stops(), 1, event);
    await sign.show([]);
    assert.equal(windows.length, 2);
    sign.hide();
    assert.equal(stops(), 1, event);
    assert.equal(windows[1].isGone, true);
  }
});

test('a lost sign is destroyed only after its own event is over', async () => {
  for (const event of ['hide', 'minimize', 'unresponsive', 'render-process-gone']) {
    const { sign, windows, stops } = buildSign();
    await sign.show([]);
    windows[0].listeners[event]();
    assert.deepEqual([stops(), windows[0].isGone], [1, false], event);
    await until(() => windows[0].isGone, 'it is destroyed');
    assert.equal(stops(), 1, event);
  }
});

test('a sign that stops answering stops every use without a click', async () => {
  const { sign, windows, stops } = buildSign(QUICK);
  await sign.show([]);
  await new Promise((resolve) => setTimeout(resolve, QUICK.unseenMs * 3));
  assert.equal(stops(), 0);
  windows[0].isAnswering = false;
  await until(() => stops() === 1, 'it is stopped');
  await until(() => windows[0].isGone, 'it is destroyed');
});

test('no use begins before the sign has said it is seen', async () => {
  const { sign, windows, stops } = buildSign(QUICK);
  const shown = sign.show([]);
  windows[0].isAnswering = false;
  await assert.rejects(shown, /closed/);
  assert.equal(windows[0].isShown, true);
  assert.equal(stops(), 1);
});

test('a sign that was taken away is not asked any more', async () => {
  const { sign, windows, stops } = buildSign(QUICK);
  await sign.show([]);
  sign.hide();
  let asked = 0;
  windows[0].answer = () => { asked += 1; };
  await new Promise((resolve) => setTimeout(resolve, QUICK.unseenMs * 2));
  assert.deepEqual([asked, stops()], [0, 0]);
});

function openSignPage({ isVisible }) {
  const frames = [];
  const page = { answers: 0, frames, isVisible };
  const element = { addEventListener() {} };
  const bridge = { get: async () => [], stop() {}, onChanged() {}, onAsked: (ask) => { page.ask = ask; }, seen: () => { page.answers += 1; } };
  const document = { getElementById: () => element, get visibilityState() { return page.isVisible ? 'visible' : 'hidden'; } };
  const context = { document, window: { starfireSign: bridge }, requestAnimationFrame: (draw) => frames.push(draw) };
  vm.runInNewContext(fs.readFileSync(path.join(PAGES, 'arty-sign.js'), 'utf8'), context);
  return page;
}

test('the sign answers only from a frame it draws and only while it is visible', () => {
  const page = openSignPage({ isVisible: true });
  page.ask();
  assert.equal(page.answers, 0);
  page.frames.shift()();
  assert.equal(page.answers, 1);
  page.ask();
  page.isVisible = false;
  page.frames.shift()();
  assert.equal(page.answers, 1);
});

test('on Linux the sign is put on every desktop after it is shown, because X11 forgets it before', async () => {
  const { sign, windows } = buildSign({ platform: 'linux' });
  await sign.show([]);
  assert.equal(windows[0].stuckWhile.at(-1), 'shown');
});

test('a sign that was moved off the screen, or lost its screen, comes back at once', async () => {
  const { sign, windows, screen, stops } = buildSign();
  await sign.show([]);
  const home = windows[0].getBounds();
  windows[0].moveTo({ x: 300, y: 200 });
  assert.deepEqual([windows[0].bounds.x, windows[0].bounds.y], [300, 200]);
  for (const away of [{ x: 5000, y: 0 }, { x: 0, y: -189 }, { x: 990, y: 100 }]) {
    windows[0].moveTo(away);
    assert.deepEqual(windows[0].getBounds(), home);
  }
  screen.displays.push({ bounds: { x: 1000, y: 0, width: 1000, height: 800 } });
  windows[0].moveTo({ x: 1200, y: 100 });
  assert.equal(windows[0].bounds.x, 1200);
  screen.displays.pop();
  screen.emit('display-removed');
  assert.deepEqual(windows[0].getBounds(), home);
  assert.equal(stops(), 0);
  sign.hide();
  screen.emit('display-metrics-changed');
});

test('a sign that cannot be brought back stops every use', async () => {
  const { sign, windows, stops } = buildSign();
  await sign.show([]);
  windows[0].setBounds = () => {};
  windows[0].moveTo({ x: 5000, y: 0 });
  await until(() => stops() === 1, 'it is stopped');
  await until(() => windows[0].isGone, 'it is destroyed');
});

test('only the sign itself can read or stop through its channels', async () => {
  const { sign, windows, handlers, stops } = buildSign();
  await sign.show([{ use: 'listen' }]);
  const url = pathToFileURL(path.join(PAGES, 'arty-sign.html')).href;
  const own = { sender: windows[0].webContents, senderFrame: { url, parent: null } };
  assert.deepEqual(handlers.get(SIGN_CHANNELS.get)(own), [{ use: 'listen' }]);
  for (const event of [{ ...own, sender: {} }, { ...own, senderFrame: null }, { ...own, senderFrame: { url, parent: {} } }, { ...own, senderFrame: { url: 'https://example.org/', parent: null } }]) {
    assert.throws(() => handlers.get(SIGN_CHANNELS.stop)(event), /Refused/);
  }
  assert.equal(stops(), 0);
  handlers.get(SIGN_CHANNELS.stop)(own);
  assert.equal(stops(), 1);
});
