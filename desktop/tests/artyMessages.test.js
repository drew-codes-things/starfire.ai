const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createArtyAsks } = require('../src/artyAsks');
const { checkedMessage } = require('../src/artyMessages');
const { createArtyProgram } = require('../src/artyProgram');
const { createArtySetup } = require('../src/artySetup');
const { createArtyTold } = require('../src/artyTold');
const { createArtyUses } = require('../src/artyUses');
const { CHANNELS } = require('../src/ipc');
const { startDesktop } = require('./fixtures/desktopRig');
const { panelRig } = require('./fixtures/panelRig');
const { haveSay, isAlive, messagesIn, pidsIn, scratchFolder, STAND_IN, until } = require('./fixtures/artyRig');

const RIGHT = {
  pong: {}, set: {}, unset: { why: 'key' }, used: { use: 'listen', id: 1 }, stopped: { use: 'listen', id: 1 }, withdraw: { ask: 1 }, told: { kind: 'note', words: 'hello' },
  ask: { ask: 1, use: 'press', id: 1, title: 'Type', words: 'Type "hello"', until: 45, read: [] }, ready: { proof: 'a'.repeat(64), version: 2 },
};
const deepIn = (open, close, levels) => `${open.repeat(levels)}1${close.repeat(levels)}`;
const WRONG_VALUES = [
  'null', 'true', '0', '-1', '-0', '0.5', '1e999', '-1e999', '1e308', '9007199254740993', '"1"', '""', '" "', '"__proto__"', '"constructor"', '"toString"', '"\\ud800"', '"\\u0000"', '[]', '[[]]', '["key","x"]', '{}',
  '{"toString":1}', '{"toString":null,"valueOf":null}', '{"length":-1}', '{"length":1e9}', '{"__proto__":null}', '{"__proto__":{"type":"set"}}', '{"constructor":{"prototype":{"isBad":true}}}', '{"then":1}',
  `"${'x'.repeat(60000)}"`, `[${'1,'.repeat(9000)}1]`, deepIn('[', ']', 30000), deepIn('{"why":', '}', 8000),
];
const WRONG_LINES = ['', ' ', 'x', '{', '[]', '7', 'null', 'true', '"set"', '{}', '{"type":null}', '{"type":{"toString":1}}', '{"type":["set"]}', '{"type":"__proto__"}', '{"type":"toString"}', '{"__proto__":{"type":"set"}}', deepIn('[', ']', 30000)];

function lineOf(type, fields) {
  return `{${[['type', JSON.stringify(type)], ...fields].map(([name, json]) => `${JSON.stringify(name)}:${json}`).join(',')}}`;
}

function wrongLinesOf(type) {
  const right = Object.entries(RIGHT[type]).map(([name, value]) => [name, JSON.stringify(value)]);
  const spoiled = right.flatMap(([name]) => WRONG_VALUES.map((json) => lineOf(type, right.map(([other, was]) => [other, other === name ? json : was]))));
  return [...spoiled, ...WRONG_VALUES.map((json) => lineOf(type, [['__proto__', json], ...right])), ...WRONG_VALUES.map((json) => lineOf(type, [['unknown', json]]))];
}

const MADE_UP = [...WRONG_LINES, ...Object.keys(RIGHT).flatMap(wrongLinesOf)];

async function runProgram(t, { habits = [], ...options }) {
  let program = null;
  t.after(() => program.stop());
  const folder = scratchFolder(t);
  const logFile = path.join(folder, 'log');
  program = createArtyProgram({
    getCommand: () => ({ program: process.execPath, args: [STAND_IN, logFile, ...habits], cwd: folder }), isOldArtyRunning: async () => false, timings: { watchMs: 30, graceMs: 150 }, ...options,
  });
  await program.start();
  await until(() => program.state().state === 'on', 'it is ready');
  return { program, logFile };
}

function receiversFor(sent) {
  const send = (message) => { sent.push(message); return true; };
  const { electron, pagesDir } = panelRig();
  const uses = createArtyUses({ send, sign: { show: async () => {}, hide() {} }, endProgram() {} });
  const asks = createArtyAsks({ send, card: { open: async () => {}, close() {} }, uses, refuseProgram() {} });
  const told = createArtyTold({ electron, pagesDir, preloadPath: '', iconPath: '', isWanted: () => true });
  const setup = createArtySetup({
    getChoice: () => ({ address: 'https://starfire.example.com', voice: 'bm_george' }), key: { has: () => true, read: () => 'made-up-key' }, data: { prepare: async () => '/data' }, send, endProgram() {},
  });
  told.register();
  return { uses, asks, setup, receivers: new Map([['set', setup], ['unset', setup], ['used', uses], ['stopped', uses], ['ask', asks], ['withdraw', asks], ['told', told]]) };
}

test('hundreds of made-up wrong messages of every kind throw nowhere, and only checked fields come through', async (t) => {
  assert.ok(MADE_UP.length >= 500, String(MADE_UP.length));
  const thrown = [];
  const known = new Set(['type', 'isSound', ...Object.values(RIGHT).flatMap(Object.keys)]);
  const { uses, asks, setup, receivers } = receiversFor([]);
  t.after(() => { asks.programGone(); uses.programGone(); setup.programGone(); });
  await uses.allow('press', 'until-stopped');
  await setup.programReady();
  const taken = [];
  const onMessage = (message) => {
    try {
      taken.push(message.type);
      assert.equal(Object.getPrototypeOf(message), null);
      assert.deepEqual(Object.keys(message).filter((name) => !known.has(name)), []);
      receivers.get(message.type)?.handleMessage(message);
    } catch (error) {
      thrown.push(error.message.slice(0, 200));
    }
  };
  const { program, logFile } = await runProgram(t, { onMessage });
  haveSay(logFile, [...MADE_UP, { type: 'told', kind: 'note', words: 'the last one' }]);
  const isLast = () => taken.at(-1) === 'told' && pidsIn(logFile).length === 1;
  await until(() => isLast() && messagesIn(logFile).filter(({ type }) => type === 'ping').length > 2, 'all were read');
  assert.deepEqual([...new Set(thrown)], []);
  assert.equal({}.isBad, undefined);
  assert.equal(program.state().state, 'on');
});

test('a reason that is no text is a refusal without a reason in the app itself, not a crash', { skip: process.platform === 'win32' }, async (t) => {
  let desktop = null;
  t.after(() => desktop && desktop.quit());
  desktop = await startDesktop(t, { userData: scratchFolder(t), isOn: true, isInstalled: true, habits: ['silent-setup'] });
  await until(() => messagesIn(desktop.logFile).some(({ type }) => type === 'setup'), 'it was given the setup');
  haveSay(desktop.logFile, ['{"type":"unset","why":{"toString":1}}']);
  await until(() => desktop.trays[0].toolTip.includes('needs its address'), 'it is refused');
  desktop.trays[0].menu.find(({ label }) => label === 'Settings').click();
  assert.match((await desktop.fromSettings(CHANNELS.artyView)).message, /did not say why\.$/);
});

test('an error while a message is taken ends the program with a plain sentence and never leaves the app', async (t) => {
  t.mock.method(console, 'error', () => {});
  const { program, logFile } = await runProgram(t, { onMessage: () => { throw new Error('made up'); } });
  haveSay(logFile, [{ type: 'set' }, { type: 'set' }]);
  await until(() => program.state().state === 'problem' && !program.isRunning(), 'it is ended');
  assert.match(program.state().message, /could not take.*so it was ended\.$/);
  assert.equal(pidsIn(logFile).some(isAlive), false);
});

test('three accents on a letter are taken, more in a row are not', () => {
  const ask = (change) => checkedMessage({ type: 'ask', ...RIGHT.ask, ...change });
  const accents = (count) => `z${'\u0301'.repeat(count)}`;
  for (const field of ['title', 'words']) assert.deepEqual([ask({ [field]: accents(3) }).isSound, ask({ [field]: `a\u0301${accents(4)}` }).isSound], [true, false], field);
  assert.equal(ask({ words: `x\n${'\u0488'.repeat(4)}` }).isSound, false);
  assert.deepEqual([checkedMessage({ type: 'told', kind: 'note', words: accents(3) }).words, checkedMessage({ type: 'told', kind: 'note', words: accents(4) })], [accents(3), null]);
});
