const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { FILES_CHANNELS, registerFilesBridge, sendFilesEvent } = require('../src/webBridge');
const { createStarfireModels } = require('../src/starfireModels');

const ADDRESS = 'https://starfire.example.com';
const PAGE = { url: `${ADDRESS}/`, parent: null };
const CHOICE = { endpointId: 'home', model: 'little-model' };
const QUESTION = { text: 'hi', mode: 'ask', ...CHOICE };

function setup({ hasGesture = true, isMain = true } = {}) {
  const handlers = new Map();
  const listeners = new Map();
  const calls = [];
  const note = (name) => (request) => { calls.push([name, request]); return { ok: true }; };
  registerFilesBridge({
    ipcMain: { handle: (channel, handler) => handlers.set(channel, handler), on: (channel, handler) => listeners.set(channel, handler) },
    controller: { get: () => ({ address: ADDRESS }) }, isMainWindow: () => isMain, consumeGesture: () => hasGesture,
    folder: { open: note('open'), ask: note('ask'), stop: note('stop'), close: note('close') },
  });
  return { handlers, listeners, calls, call: (channel, frame, request) => handlers.get(channel)({ senderFrame: frame, sender: {} }, request) };
}

test('the starfire page can open, ask, stop and close, and nothing else', async () => {
  const { call, calls, handlers } = setup();
  await call(FILES_CHANNELS.open, PAGE, CHOICE);
  await call(FILES_CHANNELS.ask, PAGE, QUESTION);
  await call(FILES_CHANNELS.stop, PAGE, {});
  await call(FILES_CHANNELS.close, PAGE, {});
  assert.deepEqual(calls.map(([name]) => name), ['open', 'ask', 'stop', 'close']);
  assert.equal(handlers.size, 4);
});

test('another origin, a frame inside the page or another window is refused on every call', async () => {
  const frames = [{ url: 'https://evil.example/', parent: null }, { url: 'http://starfire.example.com/', parent: null }, { url: `${ADDRESS}.evil.example/`, parent: null }, { url: `${ADDRESS}/`, parent: PAGE }, { url: 'about:blank', parent: null }, null];
  const requests = { open: CHOICE, ask: QUESTION, stop: {}, close: {} };
  for (const [name, request] of Object.entries(requests)) {
    const rig = setup();
    for (const frame of frames) await assert.rejects(rig.call(FILES_CHANNELS[name], frame, request), /Refused/);
    const elsewhere = setup({ isMain: false });
    await assert.rejects(elsewhere.call(FILES_CHANNELS[name], PAGE, request), /Refused/);
    assert.deepEqual([...rig.calls, ...elsewhere.calls], []);
  }
});

test('the bridge is only offered to the starfire page', () => {
  const { listeners } = setup();
  const offered = (frame) => { const event = { senderFrame: frame }; listeners.get(FILES_CHANNELS.offered)(event); return event.returnValue; };
  assert.equal(offered(PAGE), true);
  assert.equal(offered({ url: 'https://evil.example/', parent: null }), false);
});

test('the page cannot name a folder, a file or a command', async () => {
  const { call, calls } = setup();
  for (const request of [{ ...CHOICE, folder: '/etc' }, { endpointId: 'home' }, { ...CHOICE, model: 7 }, null, [], 'x']) {
    assert.equal((await call(FILES_CHANNELS.open, PAGE, request)).reason, 'bad_request');
  }
  assert.equal((await call(FILES_CHANNELS.ask, PAGE, { ...QUESTION, command: 'ls' })).reason, 'bad_request');
  assert.deepEqual(calls, []);
});

test('opening needs a click of the person', async () => {
  const { call, calls } = setup({ hasGesture: false });
  assert.equal((await call(FILES_CHANNELS.open, PAGE, CHOICE)).reason, 'click');
  assert.deepEqual(calls, []);
});

test('events go only to the starfire page', () => {
  const sent = [];
  const windowAt = (frame, isDestroyed = false) => ({ isDestroyed: () => isDestroyed, webContents: { mainFrame: { ...frame, send: (channel, value) => sent.push([channel, value]) } } });
  sendFilesEvent({ window: windowAt({ url: 'https://evil.example/', parent: null }), address: ADDRESS, value: 1 });
  sendFilesEvent({ window: windowAt(PAGE, true), address: ADDRESS, value: 2 });
  sendFilesEvent({ window: null, address: ADDRESS, value: 3 });
  sendFilesEvent({ window: windowAt(PAGE), address: ADDRESS, value: 4 });
  assert.deepEqual(sent, [[FILES_CHANNELS.event, 4]]);
});

test('starfire is asked with the signed-in session, never following a redirect', async () => {
  const asked = [];
  const models = createStarfireModels({ getAddress: () => ADDRESS, session: { fetch: async (url, options) => { asked.push([url, options]); return Response.json({ local: true, model: 'little-model' }); } } });
  assert.equal((await models.describeModel(CHOICE)).local, true);
  await models.complete({ a: 1 });
  await models.complete({ a: 1 }, undefined, 'reply-1');
  assert.equal(asked[0][0], `${ADDRESS}/api/desktop-files/model?endpoint_id=home&model=little-model`);
  assert.equal(asked[1][0], `${ADDRESS}/api/desktop-files/chat/completions`);
  for (const [, options] of asked) {
    assert.equal(options.redirect, 'error');
    assert.equal(options.credentials, 'include');
    assert.equal(options.headers['X-Starfire-Client'], '1');
  }
  assert.deepEqual(asked.map(([, options]) => options.headers['X-Starfire-Carries-On']), [undefined, undefined, 'reply-1']);
});

test('a server that does not say where the model runs is never taken as local', async () => {
  const answers = [Response.json({ model: 'x' }), Response.json({ local: 'yes' }), Response.json({ detail: 'Not Found' }, { status: 404 }), new Response('<html>'), Response.json({ local: true }, { status: 500 })];
  for (const answer of answers) {
    await assert.rejects(createStarfireModels({ getAddress: () => ADDRESS, session: { fetch: async () => answer } }).describeModel(CHOICE));
  }
});

test('the page gets five plain calls and never the message channel itself', async () => {
  const exposed = {};
  const invoked = [];
  const heard = [];
  const electron = {
    contextBridge: { exposeInMainWorld: (name, api) => { exposed[name] = api; } },
    ipcRenderer: {
      sendSync: (channel) => channel === FILES_CHANNELS.offered, invoke: async (...args) => { invoked.push(JSON.parse(JSON.stringify(args))); },
      on: (channel, listener) => listener({ sender: 'raw' }, 'event value'),
    },
  };
  vm.runInNewContext(`(function (require) { ${fs.readFileSync(path.join(__dirname, '..', 'preload-web.js'), 'utf8')} })`, {})(() => electron);
  assert.deepEqual(Object.keys(exposed), ['starfireDesktopFiles']);
  const files = exposed.starfireDesktopFiles;
  assert.deepEqual(Object.keys(files).sort(), ['ask', 'close', 'onEvent', 'open', 'stop']);
  await files.open('home', { toString: () => 'x' });
  await files.ask('hi', 'home', 'little-model', 'ask', 'extra');
  files.onEvent((...args) => heard.push(args));
  assert.deepEqual(invoked, [[FILES_CHANNELS.open, { endpointId: 'home', model: '' }], [FILES_CHANNELS.ask, QUESTION]]);
  assert.deepEqual(heard, [['event value']]);
});
