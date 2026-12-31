const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const vm = require('node:vm');
const { createArtyParts } = require('../src/artyParts');
const { createVoiceParts } = require('../src/voiceParts');
const { artyLines, artyToolTip } = require('../src/artyTray');
const { SIGN_CHANNELS } = require('../src/artySign');
const { applySettingsPatch, DEFAULT_SETTINGS } = require('../src/settings');
const { entryFor, tarball } = require('./fixtures/tarball');
const { scratchFolder, until } = require('./fixtures/artyRig');

const ROOT = path.join(__dirname, '..');

async function build(t, { isOn = false, isHeld = false, agrees = true, ...given } = {}) {
  const archive = tarball([{ name: 'bin/arty', content: 'x', mode: 0o755 }]);
  const server = http.createServer((request, response) => { if (isHeld) response.write(archive.subarray(0, 20)); else response.end(archive); });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  t.after(() => { server.closeAllConnections(); server.close(); });
  const { folder = path.join(scratchFolder(t), 'arty-parts'), parts = entryFor(archive, `http://127.0.0.1:${server.address().port}/a`) } = given;
  const calls = [];
  const asked = [];
  let isSwitchedOn = isOn;
  let state = 'off';
  const arty = createArtyParts({
    parts, folder, files: createVoiceParts({ folder, parts, isAllowedUrl: () => true, freeBytes: async () => 1e12 }),
    program: { start: async () => { calls.push('start'); state = 'on'; }, stop: async () => { calls.push('stop'); state = 'off'; }, state: () => ({ state, message: '' }), isRunning: () => state === 'on' },
    uses: { list: () => [], stopAll() {}, allow: async () => ({ ok: true }), stop() {} },
    setup: { state: () => ({ state: 'on', message: '' }), view: () => ({}), isKeyOnDisk: () => false }, data: { exists: () => false },
    isSwitchedOn: () => isSwitchedOn, saveSwitch: (next) => { isSwitchedOn = next; return { ok: true }; },
    confirmDownload: async (about) => { asked.push(about); return agrees; },
  });
  return { arty, calls, asked, folder, parts, setState: (next) => { state = next; } };
}

test('switching on asks once, fetches and starts; switching on again asks nothing', async (t) => {
  const { arty, asked, folder } = await build(t);
  assert.equal((await arty.allow('listen', 'once')).ok, false);
  assert.deepEqual(await arty.turnOn(), { ok: true });
  await until(() => arty.view().state === 'on', 'it runs');
  assert.equal(asked.length, 1);
  assert.deepEqual([asked[0].folder, asked[0].download, asked[0].unpacked], [folder, '1 MB', '1 MB']);
  await arty.turnOff();
  await arty.turnOn();
  await until(() => arty.view().state === 'on', 'it runs again');
  assert.equal(asked.length, 1);
});

test('switching off in the middle of the download stops it and keeps what is there', async (t) => {
  const { arty, calls, folder, parts } = await build(t, { isHeld: true });
  await arty.turnOn();
  await until(() => (arty.view().progress || {}).done === 20, 'some of it is here');
  assert.equal(arty.view().state, 'fetching');
  assert.equal(arty.isBusy(), true);
  await arty.turnOff();
  assert.equal(arty.view().state, 'off');
  assert.equal(arty.isBusy(), false);
  assert.equal(calls.includes('start'), false);
  assert.deepEqual(fs.readdirSync(folder), [`${parts.sha256}.part`]);
});

test('a download that was agreed to goes on after a restart, a new one waits for a click', async (t) => {
  const first = await build(t, { isOn: true });
  first.arty.start();
  assert.equal(first.arty.view().state, 'problem');
  assert.equal(fs.existsSync(first.folder), false);
  const second = await build(t, { isOn: true });
  fs.mkdirSync(second.folder);
  fs.writeFileSync(path.join(second.folder, `${second.parts.sha256}.part`), '');
  second.arty.start();
  await until(() => second.arty.view().state === 'on', 'it runs');
  assert.deepEqual([first.asked, second.asked], [[], []]);
});

test('with its models gone the switch names them and fetches nothing by itself', async (t) => {
  const { arty, asked, folder, parts } = await build(t, { isOn: true });
  parts.models = [{ url: 'https://example.org/m', bytes: 5, sha256: 'c'.repeat(64), path: 'models/voice/m.onnx' }];
  fs.mkdirSync(path.join(folder, 'installed', 'bin'), { recursive: true });
  fs.writeFileSync(path.join(folder, 'installed', 'bin', 'arty'), 'x');
  fs.writeFileSync(path.join(folder, 'installed.json'), JSON.stringify({ sha256: parts.sha256 }));
  const fresh = await build(t, { isOn: true, folder, parts });
  fresh.arty.start();
  assert.equal(fresh.arty.view().state, 'problem');
  assert.match(fresh.arty.view().message, /missing.*voice\/m\.onnx/);
  assert.deepEqual([arty.view().hasFiles, asked, fresh.asked, fresh.calls], [true, [], [], []]);
});

test('closing the app stops everything and takes no new work', async (t) => {
  const { arty, calls } = await build(t);
  await arty.turnOn();
  await until(() => arty.isBusy(), 'it is busy');
  await arty.close();
  assert.equal(calls.at(-1), 'stop');
  assert.equal((await arty.turnOn()).ok, false);
});

test('quitting also waits when the program is between two starts', async (t) => {
  const { arty, setState } = await build(t, { isOn: true });
  setState('starting');
  assert.equal(arty.isBusy(), true);
  setState('problem');
  assert.equal(arty.isBusy(), false);
});

test('the switch cannot be turned through the ordinary settings', () => {
  assert.equal(DEFAULT_SETTINGS.artyParts, false);
  assert.equal(applySettingsPatch(DEFAULT_SETTINGS, { artyParts: true }).ok, false);
});

test('the tray names the state and offers a stop only while Arty is in use', () => {
  const uses = [{ use: 'listen', doing: 'listening' }, { use: 'look', doing: 'looking at your screen' }];
  assert.deepEqual(artyLines({ isOn: false, state: 'off', uses: [] }), []);
  assert.equal(artyToolTip({ isOn: false, state: 'off', uses: [] }), 'starfire');
  for (const state of ['fetching', 'starting', 'on', 'other', 'problem']) assert.doesNotMatch(artyToolTip({ isOn: true, state, uses: [] }), /undefined/);
  assert.equal(artyToolTip({ isOn: true, state: 'on', uses }), 'starfire: Arty is listening, looking at your screen');
  assert.deepEqual(artyLines({ isOn: true, state: 'on', uses: [] }).map(({ label }) => label), [undefined, 'Arty is ready']);
  assert.equal(artyLines({ isOn: true, state: 'on', uses }).at(-1).label, 'Stop Arty now');
});

test('the sign has its own small bridge', () => {
  const channels = [...fs.readFileSync(path.join(ROOT, 'preload-sign.js'), 'utf8').matchAll(/'(starfire[a-z-]*:[a-z-]+)'/g)].map((match) => match[1]);
  assert.deepEqual(channels.sort(), Object.values(SIGN_CHANNELS).sort());
  assert.ok(JSON.parse(fs.readFileSync(path.join(ROOT, 'package.json'), 'utf8')).build.files.includes('preload-sign.js'));
});

async function openPage(view, answers = {}) {
  const html = fs.readFileSync(path.join(ROOT, 'pages', 'settings.html'), 'utf8');
  const elements = new Map();
  const calls = [];
  const byId = (id) => {
    assert.ok(html.includes(`id="${id}"`), id);
    if (!elements.has(id)) elements.set(id, { id, dataset: {}, textContent: '', hidden: false, checked: false, listeners: {}, addEventListener(name, handler) { this.listeners[name] = handler; } });
    return elements.get(id);
  };
  const call = (name) => async (...args) => { calls.push([name, ...args]); return answers[name] || { ok: true }; };
  const bridge = { artyView: async () => view, artySwitch: call('artySwitch'), artyRemove: call('artyRemove'), artyAllow: call('artyAllow'), artyStop: call('artyStop'), artySetup: call('artySetup'), artyTest: call('artyTest'), artyTold: call('artyTold'), artyRemoveKey: call('artyRemoveKey') };
  vm.runInNewContext(fs.readFileSync(path.join(ROOT, 'pages', 'settings-arty.js'), 'utf8'), { window: { starfireDesktop: bridge }, document: { hidden: false, getElementById: byId }, setInterval() {} });
  const wait = () => new Promise((resolve) => setImmediate(resolve));
  await wait();
  return { byId, calls, wait };
}

test('the settings page shows the state and the refusal, and puts the switch back', async () => {
  const view = { isOn: false, state: 'off', message: '', progress: null, hasFiles: false, uses: [] };
  const { byId, calls, wait } = await openPage(view, { artySwitch: { ok: false, error: 'No voice parts yet.' } });
  byId('arty-switch').checked = true;
  byId('arty-switch').listeners.change();
  await wait();
  assert.deepEqual(calls, [['artySwitch', true]]);
  assert.equal(byId('arty-message').textContent, 'No voice parts yet.');
  assert.equal(byId('arty-switch').checked, false);
  assert.deepEqual([byId('arty-uses').hidden, byId('arty-remove').hidden, byId('arty-again').hidden], [true, true, true]);
});

test('the settings page offers once, until stopped, and stop', async () => {
  const view = { isOn: true, state: 'on', message: '', progress: null, hasFiles: true, uses: [{ use: 'look', mode: 'once' }] };
  const { byId, calls, wait } = await openPage(view);
  assert.deepEqual([byId('arty-look-once').hidden, byId('arty-look-stop').hidden, byId('arty-listen-once').hidden, byId('arty-listen-stop').hidden], [true, false, false, true]);
  byId('arty-listen-once').listeners.click();
  byId('arty-press-keep').listeners.click();
  byId('arty-look-stop').listeners.click();
  await wait();
  assert.deepEqual(calls, [['artyAllow', 'listen', 'once'], ['artyAllow', 'press', 'until-stopped'], ['artyStop', 'look']]);
});

const SETUP = { address: '', voice: 'bm_george', showsTold: true, suggestedAddress: 'https://starfire.example.com', hasKey: false, isKeyKept: true };
const ON = { isOn: true, state: 'setup', message: 'It needs a key.', progress: null, hasFiles: true, uses: [] };

test('the settings page shows the setup only while the switch is on', async () => {
  const off = await openPage({ ...ON, isOn: false, state: 'off' });
  assert.deepEqual([off.byId('arty-setup').hidden, off.byId('arty-told-row').hidden], [true, true]);
  const { byId } = await openPage({ ...ON, setup: SETUP });
  assert.deepEqual([byId('arty-setup').hidden, byId('arty-told-row').hidden, byId('arty-remove-key').hidden, byId('arty-uses').hidden], [false, false, true, true]);
  assert.deepEqual([byId('arty-address').value, byId('arty-voice').value, byId('arty-key').value], ['https://starfire.example.com', 'bm_george', '']);
});

test('the settings page saves the setup, empties the key field and says how the key is kept', async () => {
  const setup = { ...SETUP };
  const { byId, calls, wait } = await openPage({ ...ON, setup });
  byId('arty-key').value = ' sf_made-up ';
  byId('arty-voice').value = 'af_sky';
  setup.hasKey = true;
  setup.voice = 'af_sky';
  byId('arty-save').listeners.click();
  await wait();
  assert.deepEqual(calls, [['artySetup', 'https://starfire.example.com', 'af_sky', 'sf_made-up']]);
  assert.deepEqual([byId('arty-key').value, byId('arty-setup-message').textContent, byId('arty-remove-key').hidden], ['', 'Saved.', false]);
  assert.match(byId('arty-key-note').textContent, /encrypted.*not shown again/);
  const { byId: inMemory } = await openPage({ ...ON, setup: { ...SETUP, hasKey: true, isKeyKept: false } });
  assert.match(inMemory('arty-key-note').textContent, /until starfire Desktop closes.*asked for again/);
});

test('a refused setup keeps what was typed, and the test and the small window have their own controls', async () => {
  const { byId, calls, wait } = await openPage({ ...ON, setup: SETUP }, { artySetup: { ok: false, error: 'No.' }, artyTest: { ok: true, said: 'starfire answered.' } });
  byId('arty-key').value = 'sf_typed';
  byId('arty-save').listeners.click();
  await wait();
  assert.deepEqual([byId('arty-key').value, byId('arty-setup-message').textContent], ['sf_typed', 'No.']);
  byId('arty-test').listeners.click();
  await wait();
  assert.equal(byId('arty-setup-message').textContent, 'starfire answered.');
  byId('arty-told').checked = false;
  byId('arty-told').listeners.change();
  byId('arty-remove-key').listeners.click();
  await wait();
  assert.deepEqual(calls.slice(1), [['artyTest'], ['artyTold', false], ['artyRemoveKey']]);
});

test('the settings page shows beside the uses what this desktop cannot do', async () => {
  const view = { isOn: true, state: 'on', message: '', progress: null, hasFiles: true, uses: [] };
  assert.equal((await openPage({ ...view, notes: ['No sign here.', 'No lock here.'] })).byId('arty-notes').textContent, 'No sign here. No lock here.');
  assert.equal((await openPage(view)).byId('arty-notes').textContent, '');
});
