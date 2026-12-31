const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { CARDS_APART_MS, createArtyAsks, MOST_CARDS_A_MINUTE } = require('../src/artyAsks');
const { createArtyProgram } = require('../src/artyProgram');
const { createArtySetup } = require('../src/artySetup');
const { createArtyTold } = require('../src/artyTold');
const { createArtyUses } = require('../src/artyUses');
const { isArtyVoice } = require('../src/settings');
const { partsFor } = require('../src/voiceParts');
const { haveSay, messagesIn, scratchFolder, until } = require('./fixtures/artyRig');
const { panelRig } = require('./fixtures/panelRig');

const FILE = path.join(__dirname, 'fixtures', 'desktop_app_lines.json');
const PLAIN_ARTY = path.join(__dirname, 'fixtures', 'plainArty.js');
const SAME_IN_BOTH_REPOSITORIES = { 2: '3389c3ad67132aa6ccd3bb4e7abf63c869c434b67b33241e2959c3b4fc34a0d3' };
const LINES = JSON.parse(fs.readFileSync(FILE, 'utf8'));
const TO_THE_PROGRAM = LINES['to the program'];
const TO_THE_APP = LINES['to the app'];
const BETWEEN_QUESTIONS_MS = 3000;
const TIMINGS = { watchMs: 60000, graceMs: 150, startupMs: 5000, stuckMs: 5000, restartDelaysMs: [] };
const skip = process.platform === 'win32';
const lineNamed = (lines, wanted) => lines.find(({ name }) => name === wanted).line;
const SETUP = lineNamed(TO_THE_PROGRAM.right, 'setup');
const READY = lineNamed(TO_THE_APP.right, 'ready');
const ASK = lineNamed(TO_THE_APP.right, 'ask after nothing');

function build(t, { hasKey = true } = {}) {
  const logFile = path.join(scratchFolder(t), 'log');
  const realRandomBytes = crypto.randomBytes;
  t.mock.method(crypto, 'randomBytes', (size) => (size === LINES.secret.length / 2 ? Buffer.from(LINES.secret, 'hex') : realRandomBytes(size)));
  const cards = [];
  const time = { waited: 0 };
  const rig = panelRig();
  const program = createArtyProgram({
    getCommand: () => ({ program: process.execPath, args: [PLAIN_ARTY, logFile], cwd: path.dirname(logFile) }), isOldArtyRunning: async () => false, timings: TIMINGS,
    onReady: () => setup.programReady(), onMessage: (message) => receivers.get(message.type)?.handleMessage(message),
    onGone: () => [asks, uses, setup].forEach((part) => part.programGone()),
  });
  const { address, key, voice, data } = SETUP;
  const setup = createArtySetup({
    getChoice: () => ({ address, voice }), saveChoice: () => ({ ok: true }), send: program.send, endProgram: program.endSlowSetup,
    key: { has: () => hasKey, read: () => key, isKept: () => true }, data: { prepare: async () => data },
  });
  const uses = createArtyUses({ send: program.send, sign: { show: async () => {}, hide() {} }, endProgram: program.endAtOnce, onEnd: (use) => asks.useEnded(use) });
  const asks = createArtyAsks({
    send: program.send, uses, refuseProgram: program.refuse, now: () => Date.now() + time.waited, card: { open: async (question, decide) => cards.push({ question, decide }), close() { cards.length = 0; } },
  });
  const told = createArtyTold({ electron: rig.electron, pagesDir: rig.pagesDir, preloadPath: '', iconPath: '', isWanted: () => true });
  told.register();
  const receivers = new Map([['set', setup], ['unset', setup], ['used', uses], ['stopped', uses], ['ask', asks], ['withdraw', asks], ['told', told]]);
  t.after(program.stop);
  const say = (...lines) => haveSay(logFile, lines);
  const heard = () => messagesIn(logFile);
  const hears = (type) => until(() => heard().find((message) => message.type === type), `the program hears ${type}`);
  const waitForNextQuestion = () => { time.waited += BETWEEN_QUESTIONS_MS; };
  return { program, setup, uses, cards, rig, say, heard, hears, waitForNextQuestion };
}

async function startSetUp(t) {
  const app = build(t);
  await app.program.start();
  app.say(READY);
  await app.hears('setup');
  app.say({ type: 'set' });
  await until(() => app.setup.state().state === 'on', 'it is set up');
  await app.uses.allow('press', 'once');
  await app.hears('allow');
  return app;
}

function isAnswerNo(ask) {
  return ({ type, ask: answered, allowed }) => type === 'answer' && answered === ask && allowed === false;
}

test('the lines are the ones both repositories agreed on for this version', () => {
  assert.equal(crypto.createHash('sha256').update(fs.readFileSync(FILE)).digest('hex'), SAME_IN_BOTH_REPOSITORIES[LINES.version]);
});

test('the pause between two cards and the most in a minute are the agreed ones', () => {
  assert.deepEqual({ 'seconds between cards': CARDS_APART_MS / 1000, 'cards in a minute': MOST_CARDS_A_MINUTE }, LINES.limits);
});

test('a voice is taken by the agreed rule', () => {
  assert.deepEqual(LINES.voices.right.filter(isArtyVoice), LINES.voices.right);
  assert.deepEqual(LINES.voices.wrong.filter(isArtyVoice), []);
});

test('a model is taken only with a path that starts at models', () => {
  const entry = { url: 'https://example.org/a.tar.gz', bytes: 5, sha256: 'a'.repeat(64), unpackedBytes: 9, program: 'bin/arty', programSha256: 'b'.repeat(64) };
  const read = (place) => partsFor({ version: 1, systems: { here: { ...entry, models: [{ url: 'https://example.org/m', bytes: 5, sha256: 'c'.repeat(64), path: place }] } } }, 'here');
  for (const place of LINES.models.right) assert.equal(read(place).models[0].path, place);
  for (const place of LINES.models.wrong) assert.throws(() => read(place), /not valid/, place);
});

test('the app says each right line to the program, word for word, and nothing else', { skip }, async (t) => {
  const app = await startSetUp(t);
  app.say(ASK);
  await until(() => app.cards.length === 1, 'the card is up');
  app.cards[0].decide(true);
  await app.hears('answer');
  app.say({ ...ASK, ask: 2 });
  await app.hears('wait');
  app.uses.stop('press');
  await app.hears('stop');
  app.say({ type: 'stopped', use: 'press', id: 1 });
  await until(() => app.uses.list().length === 0, 'it stopped');
  await app.uses.allow('listen', 'until-stopped');
  await app.uses.allow('look', 'once');
  app.say({ ...ASK, ask: 3 });
  await until(() => app.heard().some(isAnswerNo(3)), 'the third question is refused');
  const said = app.heard().map((message) => (['answer', 'wait'].includes(message.type) ? { ...message, ask: 1 } : message)).map((message) => JSON.stringify(message));
  const right = TO_THE_PROGRAM.right.filter(({ name }) => name !== 'ping').map(({ line }) => JSON.stringify(line));
  assert.deepEqual([...new Set(said)].filter((line) => line !== '{"type":"ping"}').sort(), right.sort());
});

test('each right answer to the setup is understood', { skip }, async (t) => {
  for (const { name, line } of TO_THE_APP.right.filter(({ line: { type } }) => type === 'set' || type === 'unset')) {
    await t.test(name, async (each) => {
      const app = build(each);
      await app.program.start();
      app.say(READY);
      await app.hears('setup');
      app.say(line);
      await until(() => app.setup.state().state !== 'starting', 'it is answered');
      assert.equal(app.setup.state().state, line.type === 'set' ? 'on' : 'setup');
      assert.doesNotMatch(app.setup.state().message, /did not say why/);
    });
  }
});

test('each right question is shown with what was read, and goes when it is withdrawn', { skip }, async (t) => {
  const app = await startSetUp(t);
  const questions = TO_THE_APP.right.filter(({ line }) => line.type === 'ask');
  assert.equal(questions.length, 3);
  for (const [index, { line }] of questions.entries()) {
    app.waitForNextQuestion();
    app.say({ ...line, ask: index + 1 });
    await until(() => app.cards.length === 1, 'the card is up');
    assert.deepEqual(app.cards[0].question.read, line.read);
    app.say({ ...lineNamed(TO_THE_APP.right, 'withdraw'), ask: index + 1 });
    await until(() => app.cards.length === 0, 'the card is gone');
  }
  assert.equal(app.heard().some(({ type }) => type === 'answer'), false);
});

test('each right line of what was heard and said is shown', { skip }, async (t) => {
  const app = await startSetUp(t);
  const told = TO_THE_APP.right.filter(({ line }) => line.type === 'told').map(({ line }) => line);
  app.say(...told);
  const shown = () => app.rig.call('arty-told.html', 'starfire-told:get').map(({ kind, words }) => ({ type: 'told', kind, words }));
  await until(() => app.rig.windows.length === 1 && shown().length === told.length, 'all are shown');
  assert.deepEqual(shown(), told);
});

for (const { name, line } of TO_THE_APP.wrong.filter(({ then }) => then === 'end')) {
  test(`a program whose first line is wrong is ended: ${name}`, { skip }, async (t) => {
    const app = build(t);
    await app.program.start();
    app.say(line);
    await until(() => app.program.state().state === 'problem' && !app.program.isRunning(), 'it is ended');
    assert.deepEqual(app.heard().map(({ type }) => type), ['hello']);
  });
}

test('each later wrong line gets a no or nothing, and the right question after it is shown', { skip }, async (t) => {
  const app = await startSetUp(t);
  let lastAsk = 0;
  for (const { name, line, then } of TO_THE_APP.wrong.filter((wrong) => wrong.then !== 'end')) {
    await t.test(`${name}: ${then}`, async () => {
      const before = app.heard().length;
      app.waitForNextQuestion();
      if (then === 'no') lastAsk += 1;
      app.say(then === 'no' ? { ...line, ask: lastAsk } : line);
      const next = lastAsk + 1;
      app.say({ ...ASK, ask: next });
      await until(() => app.cards.length === 1, 'the right question after it is up');
      assert.equal(app.cards[0].question.ask, next);
      assert.equal(app.rig.windows.length, 0);
      assert.deepEqual(app.uses.list().map(({ use }) => use), ['press']);
      assert.equal(app.setup.state().state, 'on');
      if (then === 'no') await until(() => app.heard().some(isAnswerNo(lastAsk)), 'it is answered with no');
      assert.deepEqual(app.heard().slice(before), then === 'no' ? [{ type: 'answer', ask: lastAsk, allowed: false }] : []);
      app.say({ type: 'withdraw', ask: next });
      await until(() => app.cards.length === 0, 'the card is gone');
      lastAsk = next;
    });
  }
});
