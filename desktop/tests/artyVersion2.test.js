const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { ADDRESS, ARTY_KEY, loadPagePreload, startDesktop } = require('./fixtures/desktopRig');
const { haveSay, isAlive, linesOf, messagesIn, pidsIn, scratchFolder, until } = require('./fixtures/artyRig');
const { NOT_MESSAGES, WRONG_NUMBERS, WRONG_QUESTIONS } = require('./fixtures/wrongQuestions');
const { CHANNELS } = require('../src/ipc');
const { CARD_CHANNELS } = require('../src/artyCard');
const { TOLD_CHANNELS } = require('../src/artyTold');
const { SETTLE_MS } = require('../src/userGesture');

const skip = process.platform === 'win32';
const CARD = 'arty-card.html';
const TOLD = 'arty-told.html';
const RIGHT = { type: 'ask', ask: 1, use: 'press', id: 1, title: 'Type into Notes', words: 'Type "hello"\nPress Enter', until: 45, read: [] };
const SETUP_ANSWER_MS = 120000;
const settle = () => new Promise((resolve) => setTimeout(resolve, SETTLE_MS + 50));

async function start(t, { waitFor = 'Arty is ready', ...options } = {}) {
  let desktop = null;
  t.after(() => desktop && desktop.quit());
  desktop = await startDesktop(t, { userData: scratchFolder(t), isOn: true, isInstalled: true, ...options });
  await until(() => desktop.trays[0].toolTip.includes(waitFor), waitFor);
  desktop.trays[0].menu.find(({ label }) => label === 'Settings').click();
  await settle();
  return desktop;
}

async function clickIn(desktop, channel, ...args) {
  desktop.click(desktop.windowAt('settings.html'));
  return desktop.fromSettings(channel, ...args);
}

function ofType(desktop, type) {
  return messagesIn(desktop.logFile).filter((message) => message.type === type);
}

function cardsIn(desktop) {
  return desktop.windows.filter(({ file }) => file && file.endsWith(CARD));
}

const problemOf = async (desktop) => (await desktop.fromSettings(CHANNELS.artyView)).message;

test('the program is greeted with version 2 and set up, and the key reaches it in no other way', { skip }, async (t) => {
  const userData = scratchFolder(t);
  const desktop = await start(t, { userData });
  assert.deepEqual(ofType(desktop, 'setup'), [{ type: 'setup', address: ADDRESS, voice: 'bm_george', data: path.join(userData, 'arty-data'), keyLength: ARTY_KEY.length }]);
  assert.ok(linesOf(desktop.logFile).includes('key outside false'));
  for (const name of fs.readdirSync(userData, { recursive: true }).map((entry) => path.join(userData, String(entry))).filter((file) => fs.statSync(file).isFile())) {
    assert.equal(fs.readFileSync(name).includes(ARTY_KEY), false, name);
  }
  assert.equal(JSON.stringify([await desktop.fromSettings(CHANNELS.artyView), await desktop.fromSettings(CHANNELS.getSettings)]).includes(ARTY_KEY), false);
});

test('a program that proved version 2 and then never answers the setup is ended, and not called another version', { skip }, async (t) => {
  const realTimeout = global.setTimeout;
  t.mock.method(global, 'setTimeout', (action, ms, ...rest) => realTimeout(action, ms === SETUP_ANSWER_MS ? 50 : ms, ...rest));
  const desktop = await start(t, { habits: ['silent-setup'], waitFor: 'has a problem' });
  assert.equal(await problemOf(desktop), 'Arty took too long to get ready, so it was ended. Press Try again.');
  await until(() => !pidsIn(desktop.logFile).some(isAlive), 'it is ended');
});

test('a program of version 1, which never answers the setup, is refused with a plain sentence', { skip }, async (t) => {
  const desktop = await start(t, { habits: ['version-1'], waitFor: 'has a problem' });
  assert.match(await problemOf(desktop), /made for another version of starfire Desktop.*fetch them again\.$/);
  assert.equal((await clickIn(desktop, CHANNELS.artyAllow, { use: 'listen', mode: 'once' })).ok, false);
  assert.deepEqual(ofType(desktop, 'allow'), []);
  await until(() => !pidsIn(desktop.logFile).some(isAlive), 'it is ended');
});

test('without a key nothing can be allowed until the settings have one, and then the same program goes on', { skip }, async (t) => {
  const desktop = await start(t, { isSetUp: false, waitFor: 'needs its address' });
  const refused = await clickIn(desktop, CHANNELS.artyAllow, { use: 'listen', mode: 'once' });
  assert.match(refused.error, /address.*key.*voice/);
  const values = { address: ADDRESS, voice: 'bm_george', key: ARTY_KEY };
  assert.equal((await desktop.fromSettings(CHANNELS.artySetup, values)).ok, false, 'not without a click');
  assert.deepEqual(await clickIn(desktop, CHANNELS.artySetup, values), { ok: true });
  await until(() => desktop.trays[0].toolTip.endsWith('Arty is ready'), 'it is ready');
  assert.deepEqual(await clickIn(desktop, CHANNELS.artyAllow, { use: 'listen', mode: 'once' }), { ok: true });
  assert.equal(pidsIn(desktop.logFile).length, 1);
});

test('one wrong key can be put right in the same program; after that, a change or a removed key starts a new one', { skip }, async (t) => {
  const desktop = await start(t, { habits: ['unset-first'], waitFor: 'needs its address' });
  assert.match(await problemOf(desktop), /refused with this key/);
  await clickIn(desktop, CHANNELS.artySetup, { address: ADDRESS, voice: 'af_sky', key: '' });
  await until(() => desktop.trays[0].toolTip.endsWith('Arty is ready'), 'it is ready');
  assert.equal(pidsIn(desktop.logFile).length, 1);
  assert.deepEqual(ofType(desktop, 'setup').map(({ voice }) => voice), ['bm_george', 'af_sky']);
  assert.equal((await clickIn(desktop, CHANNELS.artyRemoveKey)).ok, true);
  await until(() => pidsIn(desktop.logFile).length === 2 && desktop.trays[0].toolTip.includes('needs its address'), 'a new program without a key');
  assert.equal((await desktop.fromSettings(CHANNELS.artyView)).setup.hasKey, false);
  assert.equal(ofType(desktop, 'setup').length, 2);
});

test('a key that the program prints before it crashes does not reach the log', { skip }, async (t) => {
  const printed = [];
  t.mock.method(console, 'error', (text) => printed.push(text));
  const desktop = await startDesktop(t, { userData: scratchFolder(t), isOn: true, isInstalled: true, habits: ['leaks-key'] });
  t.after(() => desktop.quit());
  await until(() => printed.some((text) => text.includes('could not use')), 'it is logged');
  assert.equal(printed.join().includes(ARTY_KEY), false);
  assert.match(printed.join(), /could not use \[secret\]/);
});

async function withPress(t, options) {
  const desktop = await start(t, options);
  assert.deepEqual(await clickIn(desktop, CHANNELS.artyAllow, { use: 'press', mode: 'until-stopped' }), { ok: true });
  await until(() => ofType(desktop, 'allow').length === 1, 'the program is told');
  return desktop;
}

test('every wrong line is refused without a card, and a right question after them still gets its yes', { skip }, async (t) => {
  const desktop = await withPress(t);
  const wrong = Object.values(WRONG_QUESTIONS).map((change, index) => ({ ...RIGHT, ask: index + 1, ...change }));
  const ignored = [...NOT_MESSAGES, ...Object.values(WRONG_NUMBERS).map((ask) => ({ ...RIGHT, ask })), { ...RIGHT, ask: wrong.length }, { type: 'withdraw', ask: 1 }, { type: 'unset', why: 'key' },
    { type: 'told', kind: 'page', words: 'x' }, { type: 'told', kind: 'note', words: 'x'.repeat(2001) }];
  assert.ok(wrong.length >= 40, String(wrong.length));
  haveSay(desktop.logFile, [...wrong, ...ignored]);
  await until(() => ofType(desktop, 'answer').length >= wrong.length, 'all are answered');
  const next = wrong.length + 1;
  haveSay(desktop.logFile, [{ ...RIGHT, ask: next }]);
  await until(() => cardsIn(desktop).length === 1 && cardsIn(desktop)[0].isVisible(), 'the card is up');
  assert.deepEqual(ofType(desktop, 'answer'), wrong.map(({ ask }) => ({ type: 'answer', ask, allowed: false })));
  assert.equal(desktop.windowAt(TOLD), undefined);
  assert.equal(desktop.trays[0].toolTip, 'starfire: Arty is using your mouse and keyboard');
  assert.equal(desktop.fromPanel(CARD, CARD_CHANNELS.get).words, RIGHT.words);
  desktop.click(desktop.windowAt(CARD));
  assert.equal(desktop.fromPanel(CARD, CARD_CHANNELS.answer, true), false);
  await settle();
  desktop.click(desktop.windowAt(CARD));
  assert.equal(desktop.fromPanel(CARD, CARD_CHANNELS.answer, true), true);
  await until(() => ofType(desktop, 'answer').length === next, 'the yes arrived');
  assert.deepEqual(ofType(desktop, 'answer').at(-1), { type: 'answer', ask: next, allowed: true });
  assert.equal(desktop.windowAt(CARD), undefined);
});

test('a question before anything is allowed, and one after the stop, is a no without a card', { skip }, async (t) => {
  const desktop = await start(t);
  haveSay(desktop.logFile, [RIGHT]);
  await until(() => ofType(desktop, 'answer').length === 1, 'too early');
  await clickIn(desktop, CHANNELS.artyAllow, { use: 'press', mode: 'until-stopped' });
  await desktop.fromSettings(CHANNELS.artyStop, 'press');
  haveSay(desktop.logFile, [{ ...RIGHT, ask: 2 }]);
  await until(() => ofType(desktop, 'answer').length === 2, 'too late');
  assert.deepEqual(ofType(desktop, 'answer').map(({ allowed }) => allowed), [false, false]);
  assert.equal(cardsIn(desktop).length, 0);
});

test('a lock, sleep, the sign, the tray and a closed card each make it a no and take the card away', { skip }, async (t) => {
  const realNow = Date.now;
  let shift = 0;
  t.mock.method(Date, 'now', () => realNow() + shift);
  const desktop = await start(t);
  const ways = [() => desktop.powerMonitor.emit('lock-screen'), () => desktop.powerMonitor.emit('suspend'), () => desktop.windowAt('arty-sign.html').hide(),
    () => desktop.trays[0].menu.find(({ label }) => label === 'Stop Arty now').click(), () => desktop.windowAt(CARD).destroy(), () => desktop.windowAt(CARD).hide()];
  for (const [index, end] of ways.entries()) {
    const number = index + 1;
    shift += 1000;
    assert.deepEqual(await clickIn(desktop, CHANNELS.artyAllow, { use: 'press', mode: 'until-stopped' }), { ok: true });
    haveSay(desktop.logFile, [{ ...RIGHT, ask: number, id: number }]);
    await until(() => desktop.windowAt(CARD) && desktop.windowAt(CARD).isVisible(), 'the card is up');
    end();
    await new Promise(setImmediate);
    assert.equal(desktop.windowAt(CARD), undefined);
    await desktop.fromSettings(CHANNELS.artyStop, 'press');
    await until(() => !desktop.windowAt('arty-sign.html') && ofType(desktop, 'answer').length === number, 'it is over');
    await until(async () => (await desktop.fromSettings(CHANNELS.artyView)).uses.length === 0, 'nothing is in use');
    assert.deepEqual(ofType(desktop, 'answer').at(-1), { type: 'answer', ask: number, allowed: false });
  }
  assert.equal(ofType(desktop, 'answer').length, ways.length);
});

test('a question the program asks by itself, and its answer, go all the way there and back', { skip }, async (t) => {
  const desktop = await start(t, { habits: ['asks'] });
  await clickIn(desktop, CHANNELS.artyAllow, { use: 'press', mode: 'until-stopped' });
  await until(() => desktop.windowAt(CARD) && desktop.windowAt(CARD).isVisible(), 'the card is up');
  desktop.fromPanel(CARD, CARD_CHANNELS.answer, false);
  await until(() => desktop.windowAt(TOLD), 'it says what came of it');
  assert.deepEqual(desktop.fromPanel(TOLD, TOLD_CHANNELS.get).map(({ words }) => words), ['It was not allowed.']);
});

test('what was heard and answered reaches the small window only, never the page', { skip }, async (t) => {
  const desktop = await start(t);
  const page = loadPagePreload(desktop, { url: `${ADDRESS}/`, parent: null });
  haveSay(desktop.logFile, [{ type: 'told', kind: 'heard', words: 'what time is it' }, { type: 'told', kind: 'answer', words: 'ten past nine' }]);
  await until(() => desktop.windowAt(TOLD) && desktop.fromPanel(TOLD, TOLD_CHANNELS.get).length === 2, 'both are shown');
  assert.equal(desktop.main.sent, undefined);
  assert.deepEqual(await page.starfireDesktopArty.state(), { state: 'on' });
  assert.throws(() => desktop.handlers.get(TOLD_CHANNELS.get)({ sender: desktop.main.webContents, senderFrame: { url: `${ADDRESS}/`, parent: null } }), /Refused/);
  await desktop.fromSettings(CHANNELS.artyTold, false);
  assert.equal(desktop.windowAt(TOLD), undefined);
  assert.equal(desktop.config().artyTold, false);
  haveSay(desktop.logFile, [{ type: 'told', kind: 'note', words: 'x' }, RIGHT]);
  await until(() => ofType(desktop, 'answer').length === 1, 'the line after it was read');
  assert.equal(desktop.windowAt(TOLD), undefined);
});

test('the sentences of one answer are one line, and the next look has a line of its own', { skip }, async (t) => {
  const desktop = await start(t);
  const say = (...words) => haveSay(desktop.logFile, words.map((text) => ({ type: 'told', kind: 'answer', words: text })));
  for (const [id, sentences] of [[1, ['It is a bill.', 'It is due on Friday.']], [2, ['It is a cat.']]]) {
    assert.deepEqual(await clickIn(desktop, CHANNELS.artyAllow, { use: 'look', mode: 'once' }), { ok: true });
    say(...sentences);
    haveSay(desktop.logFile, [{ type: 'used', use: 'look', id }]);
    await until(async () => (await desktop.fromSettings(CHANNELS.artyView)).uses.length === 0, 'the look is over');
  }
  assert.deepEqual(desktop.fromPanel(TOLD, TOLD_CHANNELS.get).map(({ words }) => words), ['It is a bill. It is due on Friday.', 'It is a cat.']);
});

test('Remove asks on its own whether the data goes too', { skip }, async (t) => {
  for (const [response, isKept] of [[1, true], [0, false]]) {
    const userData = scratchFolder(t);
    const desktop = await start(t, { userData });
    fs.writeFileSync(path.join(userData, 'arty-data', 'history'), 'mine');
    desktop.answers.dialog = response;
    assert.equal((await clickIn(desktop, CHANNELS.artyRemove)).ok, true);
    assert.equal(desktop.dialogs.length, 1);
    assert.equal(desktop.dialogs[0].buttons[desktop.dialogs[0].defaultId], 'Keep it');
    assert.equal(fs.existsSync(path.join(userData, 'arty-parts')), false);
    assert.deepEqual([fs.existsSync(path.join(userData, 'arty-data', 'history')), fs.existsSync(path.join(userData, 'arty-key'))], [isKept, isKept]);
    assert.equal((await desktop.fromSettings(CHANNELS.artyView)).hasFiles, isKept);
    await desktop.quit();
    t.mock.restoreAll();
  }
});
