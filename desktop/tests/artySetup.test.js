const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { createArtyData } = require('../src/artyData');
const { createArtyKey } = require('../src/artyKey');
const { createArtySetup } = require('../src/artySetup');
const { tryStarfire } = require('../src/artyTry');
const { applySettingsPatch, DEFAULT_SETTINGS, loadSettings, saveSettings, withArtyChoice } = require('../src/settings');
const { scratchFolder, until } = require('./fixtures/artyRig');

const KEY = 'sf_made-up-key-for-the-tests';
const ADDRESS = 'https://starfire.example.com';
const isWindows = process.platform === 'win32';

function safeStorage({ isAvailable = true, backend = 'gnome_libsecret' } = {}) {
  const flip = (buffer) => Buffer.from(buffer.map((byte) => byte ^ 0x55));
  return {
    isEncryptionAvailable: () => isAvailable, getSelectedStorageBackend: () => backend,
    encryptString: (text) => flip(Buffer.from(text)), decryptString: (encrypted) => flip(encrypted).toString(),
  };
}

function keyIn(folder, options, platform = 'linux') {
  return createArtyKey({ file: path.join(folder, 'arty-key'), safeStorage: safeStorage(options), platform });
}

test('the key is kept encrypted, readable by this user only, and is there after a restart', (t) => {
  const folder = scratchFolder(t);
  assert.deepEqual(keyIn(folder).store(KEY), { ok: true });
  const [name] = fs.readdirSync(folder);
  assert.equal(name, 'arty-key');
  assert.equal(fs.readFileSync(path.join(folder, name)).includes(KEY), false);
  if (!isWindows) assert.equal(fs.statSync(path.join(folder, name)).mode & 0o777, 0o600);
  const next = keyIn(folder);
  assert.deepEqual([next.has(), next.isKept(), next.read()], [true, true, KEY]);
  next.remove();
  assert.deepEqual([next.has(), next.read(), fs.readdirSync(folder)], [false, '', []]);
});

test('without real encryption the key stays in memory, no file is written and an old one goes', (t) => {
  for (const [options, platform] of [[{ isAvailable: false }, 'win32'], [{ backend: 'basic_text' }, 'linux'], [{ backend: 'unknown' }, 'linux']]) {
    const folder = scratchFolder(t);
    keyIn(folder).store('sf_an-older-key');
    const key = keyIn(folder, options, platform);
    assert.deepEqual([key.has(), key.isKept()], [false, false]);
    assert.equal(key.store(KEY).ok, true);
    assert.deepEqual([key.has(), key.read(), fs.readdirSync(folder)], [true, KEY, []]);
    assert.equal(keyIn(folder, options, platform).has(), false);
  }
});

test('something that is no key is not saved, and a saved key that cannot be read is asked for again', (t) => {
  const folder = scratchFolder(t);
  const key = keyIn(folder);
  key.store(KEY);
  for (const value of ['', 'short', 'has a space in it', 'two\nlines-of-it', 'x'.repeat(501), 'sf_schl\u00fcssel', undefined, 7]) assert.equal(key.store(value).ok, false, String(value));
  assert.equal(key.read(), KEY);
  const broken = createArtyKey({ file: path.join(folder, 'arty-key'), platform: 'linux', safeStorage: { ...safeStorage(), decryptString: () => { throw new Error('no'); } } });
  assert.throws(() => broken.read(), /Type it again/);
  assert.equal(broken.has(), false);
});

test('the data folder is made for this user only, and a link in its place is refused', { skip: isWindows }, async (t) => {
  const place = scratchFolder(t);
  const folder = path.join(place, 'arty-data');
  const data = createArtyData({ folder });
  assert.equal(data.exists(), false);
  assert.equal(await data.prepare(), folder);
  assert.equal(fs.statSync(folder).mode & 0o777, 0o700);
  fs.chmodSync(folder, 0o755);
  fs.writeFileSync(path.join(folder, 'history'), 'mine');
  await data.prepare();
  assert.equal(fs.statSync(folder).mode & 0o777, 0o700);
  assert.deepEqual(fs.readdirSync(folder), ['history']);
  await data.remove();
  assert.equal(data.exists(), false);
  fs.mkdirSync(path.join(place, 'other'));
  fs.symlinkSync(path.join(place, 'other'), folder);
  await assert.rejects(data.prepare(), /not a plain folder/);
});

function build(t, { choice = { address: ADDRESS, voice: 'bm_george' }, hasKey = true, ...options } = {}) {
  const folder = scratchFolder(t);
  const sent = [];
  const refusals = [];
  const key = keyIn(folder);
  if (hasKey) key.store(KEY);
  const setup = createArtySetup({
    getChoice: () => choice, saveChoice: (next) => { Object.assign(choice, next); return { ok: true }; }, key, data: createArtyData({ folder: path.join(folder, 'arty-data') }),
    send: (message) => { sent.push(message); return true; }, endProgram: () => refusals.push('refused'), ...options,
  });
  t.after(() => setup.programGone());
  return { setup, sent, refusals, choice, folder, key };
}

test('the program is given the setup once it is ready, and is on only after it said set', async (t) => {
  const { setup, sent, folder } = build(t);
  assert.equal(setup.state().state, 'starting');
  setup.handleMessage({ type: 'set' });
  await setup.programReady();
  assert.deepEqual(sent, [{ type: 'setup', address: ADDRESS, key: KEY, voice: 'bm_george', data: path.join(folder, 'arty-data') }]);
  assert.equal(setup.state().state, 'starting');
  setup.handleMessage({ type: 'set' });
  assert.equal(setup.state().state, 'on');
  setup.handleMessage({ type: 'unset', why: 'key' });
  assert.equal(setup.state().state, 'on');
  assert.equal(setup.canGiveAgain(), false);
});

test('each reason for unset is a plain sentence, also one nobody knows', async (t) => {
  const seen = new Set();
  for (const why of ['address', 'key', 'voice', 'data', 'unreachable', 'constructor', undefined, ['key', 'x']]) {
    const { setup } = build(t);
    await setup.programReady();
    setup.handleMessage({ type: 'unset', why });
    const { state, message } = setup.state();
    assert.equal(state, 'setup');
    assert.match(message, /^[A-Z].*\.$/);
    seen.add(message);
  }
  assert.equal(seen.size, 6);
});

test('one wrong setup may be followed by one more, then the program has to start again', async (t) => {
  const { setup, sent } = build(t);
  await setup.programReady();
  setup.handleMessage({ type: 'unset', why: 'key' });
  assert.equal(setup.canGiveAgain(), true);
  await setup.give();
  setup.handleMessage({ type: 'unset', why: 'key' });
  assert.equal(setup.canGiveAgain(), false);
  assert.equal(sent.length, 2);
  setup.programGone();
  await setup.programReady();
  assert.equal(sent.length, 3);
});

test('without an address or a key nothing is sent and the state says what is needed', async (t) => {
  for (const options of [{ hasKey: false }, { choice: { address: '', voice: 'bm_george' } }]) {
    const { setup, sent } = build(t, options);
    await setup.programReady();
    assert.deepEqual(sent, []);
    assert.equal(setup.state().state, 'setup');
    assert.match(setup.state().message, /address.*key.*voice/);
    assert.equal(setup.canGiveAgain(), true);
  }
});

test('a program that never answers the setup is refused, one that is gone is not', async (t) => {
  const { setup, refusals } = build(t, { answerMs: 20 });
  await setup.programReady();
  await until(() => refusals.length === 1, 'it is refused');
  const gone = build(t, { answerMs: 20 });
  await gone.setup.programReady();
  gone.setup.programGone();
  const answered = build(t, { answerMs: 20 });
  await answered.setup.programReady();
  answered.setup.handleMessage({ type: 'set' });
  await new Promise((resolve) => setTimeout(resolve, 60));
  assert.deepEqual([gone.refusals, answered.refusals], [[], []]);
});

test('a program that leaves while the setup is prepared gets nothing', async (t) => {
  const { setup, sent } = build(t);
  const giving = setup.programReady();
  setup.programGone();
  await giving;
  assert.deepEqual(sent, []);
  assert.equal(setup.state().state, 'starting');
});

test('a wrong key saves nothing else either, an empty one keeps the saved one, and the view never holds it', (t) => {
  const { setup, choice, key } = build(t);
  assert.equal(setup.save({ address: 'https://other.example.com', voice: 'af_sky', key: 'no key' }).ok, false);
  assert.equal(choice.address, ADDRESS);
  assert.equal(setup.save({ address: ADDRESS, voice: 'af_sky', key: '' }).ok, true);
  assert.deepEqual([choice.address, choice.voice, key.read()], [ADDRESS, 'af_sky', KEY]);
  assert.deepEqual(setup.view(), { address: ADDRESS, voice: 'af_sky', hasKey: true, isKeyKept: true });
  assert.equal(JSON.stringify(setup.view()).includes(KEY), false);
});

test('a new address needs the key typed again, and the old key never goes with it', (t) => {
  const { setup, choice, key } = build(t);
  const other = 'https://other.example.com';
  const refused = setup.save({ address: other, voice: 'bm_george', key: '' });
  assert.equal(refused.ok, false);
  assert.match(refused.error, /new address.*Type the app key/);
  assert.deepEqual([choice.address, key.read()], [ADDRESS, KEY]);
  assert.equal(setup.save({ address: ` ${ADDRESS.toUpperCase()}/chat `, voice: 'bm_george', key: '' }).ok, true);
  choice.address = ADDRESS;
  assert.equal(setup.save({ address: other, voice: 'bm_george', key: 'sf_another-made-up-key' }).ok, true);
  assert.deepEqual([choice.address, key.read()], [other, 'sf_another-made-up-key']);
});

test('a saved key that cannot be read now, or that is replaced, is gone before the new address is saved', (t) => {
  for (const [isKept, typed] of [[false, ''], [true, 'sf_another-made-up-key']]) {
    const folder = scratchFolder(t);
    keyIn(folder).store(KEY);
    const key = keyIn(folder, { isAvailable: isKept });
    let wasOnDisk = null;
    const { setup } = build(t, { key, saveChoice: () => { wasOnDisk = key.isOnDisk(); return { ok: false, error: 'the disk is full' }; } });
    assert.equal(setup.save({ address: 'https://other.example.com', voice: 'bm_george', key: typed }).ok, false);
    assert.equal(wasOnDisk, false);
  }
});

test('the address needs https, the voice a name, and no other page can change them', (t) => {
  assert.equal(withArtyChoice(DEFAULT_SETTINGS, { address: 'starfire.example.com/chat', voice: 'bm_george' }).settings.artyAddress, ADDRESS);
  for (const [address, voice] of [['http://127.0.0.1:8000', 'bm_george'], ['', 'bm_george'], [undefined, 'bm_george'], ['https://a:b@example.com', 'bm_george'], [ADDRESS, 'george'], [ADDRESS, '../x'], [ADDRESS, undefined]]) {
    assert.equal(withArtyChoice(DEFAULT_SETTINGS, { address, voice }).ok, false, `${address} ${voice}`);
  }
  for (const patch of [{ artyAddress: ADDRESS }, { artyVoice: 'af_sky' }, { artyTold: false }]) assert.equal(applySettingsPatch(DEFAULT_SETTINGS, patch).ok, false);
  const file = path.join(scratchFolder(t), 'config.json');
  saveSettings(file, { ...DEFAULT_SETTINGS, artyAddress: ADDRESS, artyVoice: 'af_sky', artyTold: false });
  const { settings } = loadSettings(file);
  assert.deepEqual([settings.artyAddress, settings.artyVoice, settings.artyTold], [ADDRESS, 'af_sky', false]);
  saveSettings(file, { ...DEFAULT_SETTINGS, artyAddress: 'http://example.com', artyVoice: '../x' });
  assert.deepEqual(loadSettings(file).settings, DEFAULT_SETTINGS);
});

test('the test says whether starfire answers and takes the key, and sends the key to no other place', async (t) => {
  const asked = [];
  const answers = { status: 200 };
  const server = http.createServer((request, response) => {
    asked.push([request.url, request.headers.authorization]);
    response.writeHead(answers.status, answers.status === 302 ? { Location: '/elsewhere' } : {}).end('{}');
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  t.after(() => server.close());
  const address = `http://127.0.0.1:${server.address().port}`;
  const check = async () => ({ ok: true, version: '1' });
  assert.deepEqual(await tryStarfire({ address, key: KEY, check }), { ok: true });
  answers.status = 401;
  assert.match((await tryStarfire({ address, key: KEY, check })).error, /did not take the key/);
  answers.status = 302;
  assert.match((await tryStarfire({ address, key: KEY, check })).error, /answered 302/);
  assert.deepEqual(asked, Array(3).fill(['/v1/models', `Bearer ${KEY}`]));
  const unreachable = await tryStarfire({ address, key: KEY, check: async () => ({ ok: false, error: 'Could not reach it.' }) });
  assert.deepEqual(unreachable, { ok: false, error: 'Could not reach it.' });
  assert.equal(asked.length, 3);
});

test('the test uses what is saved and also tells what Arty said', async (t) => {
  const tried = [];
  const { setup } = build(t, { tryOut: async (what) => { tried.push(what); return { ok: true }; } });
  assert.match((await setup.test()).said, /took the key\.$/);
  await setup.programReady();
  setup.handleMessage({ type: 'unset', why: 'voice' });
  assert.match((await setup.test()).error, /no voice with this name/);
  assert.deepEqual(tried[0], { address: ADDRESS, key: KEY });
  const empty = build(t, { hasKey: false, tryOut: async () => assert.fail('nothing to try') });
  assert.match((await empty.setup.test()).error, /Save the address and the key/);
});
