'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const STATIC = path.join(__dirname, '..', '..', 'static');
const { canWorkOnFolder, createFolderChat, createFolderChip, createOpeningChip, FOLDER_OPENING, FOLDER_NO_PICTURES, FOLDER_SAID_NOTHING, FOLDER_WAITING } = require(path.join(STATIC, 'desktopFilesLogic.js'));

const MODEL = { endpoint_id: 'home', id: 'little-model' };

function rig({ opened = { ok: true, folder: 'project', isLocal: true, notes: [] }, during = () => {}, answer = { ok: true, stopReason: 'end_turn' } } = {}) {
  const calls = [];
  const notes = [];
  let tell = null;
  const bridge = {
    open: async (...args) => { calls.push(['open', ...args]); return typeof opened === 'function' ? opened() : opened; },
    ask: async (...args) => { calls.push(['ask', ...args]); await during(tell); return typeof answer === 'function' ? answer() : answer; },
    stop: async () => { calls.push(['stop']); },
    close: async () => { calls.push(['close']); },
    onEvent: (listener) => { tell = listener; },
  };
  const chat = createFolderChat({ bridge, onChange: () => {}, onNote: (text) => notes.push(text) });
  return { chat, calls, notes, tell: (event) => tell(event) };
}

async function framesOf(response) {
  const text = await response.text();
  return text.split('\n\n').filter(Boolean).map((frame) => JSON.parse(frame.slice(6)));
}

function ask(chat, extra = {}) {
  return chat.ask({ text: 'hi', model: MODEL, signal: new AbortController().signal, hasPictures: false, ...extra });
}

test('the menu entry needs the bridge of starfire Desktop', () => {
  assert.equal(canWorkOnFolder(undefined), false);
  assert.equal(canWorkOnFolder({}), false);
  assert.equal(canWorkOnFolder({ open() {}, ask() {} }), true);
});

test('an answer becomes the same kind of stream the server sends', async () => {
  const { chat, calls } = rig({ during: (tell) => {
    tell({ kind: 'text', text: 'Looking.' });
    tell({ kind: 'tool', id: '1', title: 'Read a.txt', status: 'pending' });
    tell({ kind: 'waiting', isWaiting: true });
    tell({ kind: 'waiting', isWaiting: false });
    tell({ kind: 'tool', id: '1', title: 'Read a.txt', status: 'completed' });
    tell({ kind: 'text', text: 'It says one.' });
  } });
  await chat.open(MODEL, 'chat-1');
  assert.deepEqual(await framesOf(ask(chat)), [
    { delta: 'Looking.' }, { folder_step: FOLDER_WAITING }, { untrusted_read: true }, { folder_step: 'Read a.txt (done)' }, { delta: '\n\n' }, { delta: 'It says one.' },
  ]);
  assert.deepEqual(calls.at(-1), ['ask', 'hi', 'home', 'little-model', 'ask']);
});

test('two answers without a step between them stand apart, the pieces of one do not', async () => {
  const { chat } = rig({ during: (tell) => {
    tell({ kind: 'text', text: 'All ', startsAnswer: true });
    tell({ kind: 'text', text: 'over.' });
    tell({ kind: 'text', text: 'There is ', startsAnswer: true });
    tell({ kind: 'text', text: 'more.' });
    tell({ kind: 'tool', id: '1', title: 'Read a.txt', status: 'completed' });
    tell({ kind: 'text', text: 'Done.', startsAnswer: true });
  } });
  const said = (await framesOf(ask(chat))).map((frame) => frame.delta || '').join('');
  assert.equal(said, 'All over.\n\nThere is more.\n\nDone.');
});

test('a problem is an error, silence is said, and pictures are refused before anything is asked', async () => {
  const failing = rig({ answer: { ok: false, error: 'No folder is open.' } });
  assert.deepEqual(await framesOf(ask(failing.chat)), [{ error: 'No folder is open.' }]);
  assert.deepEqual(await framesOf(ask(rig().chat)), [{ delta: FOLDER_SAID_NOTHING }]);
  const pictures = rig();
  const refused = ask(pictures.chat, { hasPictures: true });
  assert.equal(refused.status, 400);
  assert.equal((await refused.json()).detail, FOLDER_NO_PICTURES);
  assert.deepEqual(pictures.calls, []);
});

test('Stop reaches the desktop app and ends the reply as stopped', async () => {
  const controller = new AbortController();
  const { chat, calls } = rig({ during: async () => { controller.abort(); } });
  await assert.rejects(ask(chat, { signal: controller.signal }).text(), { name: 'AbortError' });
  assert.deepEqual(calls.map(([name]) => name), ['ask', 'stop']);
});

test('the folder stays with its chat and closes when another chat is opened', async () => {
  const { chat, calls } = rig();
  await chat.open(MODEL, null);
  chat.follow('new-id', true);
  assert.equal(chat.isOpen(), true);
  chat.follow('new-id', false);
  assert.equal(chat.isOpen(), true);
  chat.follow('other', false);
  assert.equal(chat.isOpen(), false);
  assert.deepEqual(calls.at(-1), ['close']);
  await chat.open(MODEL, null);
  chat.follow('other', false);
  assert.equal(chat.isOpen(), false);
});

test('a folder the desktop app closed is told once, and a cancelled pick says nothing', async () => {
  const { chat, notes, tell } = rig();
  await chat.open(MODEL, '');
  tell({ kind: 'closed', error: 'ArtyCode ended.' });
  assert.equal(chat.state(), null);
  assert.deepEqual(notes, ['ArtyCode ended.']);
  for (const reason of ['cancelled', 'missing', 'viewer', 'busy']) {
    const quiet = rig({ opened: { ok: false, reason, error: '' } });
    assert.equal(await quiet.chat.open(MODEL, ''), false);
    assert.deepEqual(quiet.notes, []);
  }
  const loud = rig({ opened: { ok: false, reason: 'folder', error: 'That is the whole drive.' } });
  await loud.chat.open(MODEL, '');
  assert.deepEqual(loud.notes, ['That is the whole drive.']);
});

test('Look only is sent with every question while it is on', async () => {
  const { chat, calls } = rig();
  await chat.open(MODEL, '');
  chat.toggleLookOnly();
  await ask(chat).text();
  assert.equal(calls.at(-1)[4], 'look');
});

test('the chip shows names as text and says when the model is online', () => {
  class FakeElement {
    constructor() { this.children = []; this.attributes = {}; }
    append(...children) { this.children.push(...children); }
    setAttribute(name, value) { this.attributes[name] = value; }
    set innerHTML(value) { throw new Error(`innerHTML was set to ${value}`); }
  }
  const pressed = [];
  const chip = createFolderChip({ document: { createElement: () => new FakeElement() }, state: { name: '<b>x</b>', isLocal: false, isLookOnly: true }, onLookOnly: () => pressed.push('look'), onClose: () => pressed.push('close') });
  const [label, look, close] = chip.children;
  assert.equal(label.textContent, 'Folder: <b>x</b> (online model)');
  assert.equal(look.attributes['aria-pressed'], 'true');
  look.onclick();
  close.onclick();
  assert.deepEqual(pressed, ['look', 'close']);
});

test('the page loads the folder scripts before the ones that use them, and hides the entry by default', () => {
  const page = fs.readFileSync(path.join(STATIC, 'index.html'), 'utf8');
  const order = ['appState.js', 'desktopFilesLogic.js', 'desktopFiles.js', 'chatSend.js', 'sidebar.js', 'composerTools.js'].map((name) => page.indexOf(`<script src="${name}"></script>`));
  assert.ok(order.every((at) => at >= 0));
  assert.deepEqual(order, [...order].sort((one, other) => one - other));
  assert.match(page, /data-act="folder" id="plusFolder" hidden/);
});

test('a reply whose folder closes because its chat was left ends as stopped, not as finished or failed', async () => {
  for (const answer of [{ ok: true, stopReason: 'cancelled' }, { ok: false, error: 'ArtyCode was ended.' }]) {
    let leave = null;
    const { chat, calls } = rig({ answer, during: (tell) => { tell({ kind: 'text', text: 'Half' }); leave(); } });
    await chat.open(MODEL, 'chat-1');
    leave = () => chat.follow('', true);
    assert.deepEqual(await framesOf(ask(chat)), [{ delta: 'Half' }, { stopped: true }]);
    assert.ok(calls.some(([name]) => name === 'close'));
  }
});

test('a folder that stays open for a new chat ends its reply as usual', async () => {
  let follow = null;
  const { chat } = rig({ during: (tell) => { tell({ kind: 'text', text: 'Whole' }); follow(); } });
  await chat.open(MODEL, '');
  follow = () => chat.follow('new-id', true);
  assert.deepEqual(await framesOf(ask(chat)), [{ delta: 'Whole' }]);
});

test('a folder closed by its button or by the desktop app keeps its own message and is not marked as stopped', async () => {
  const ways = [({ chat }) => chat.close(), ({ tell }) => tell({ kind: 'closed', error: 'ArtyCode ended.' })];
  for (const closeIt of ways) {
    let closeNow = null;
    const made = rig({ answer: { ok: false, error: 'No folder is open.' }, during: () => closeNow() });
    await made.chat.open(MODEL, 'chat-1');
    closeNow = () => closeIt(made);
    assert.deepEqual(await framesOf(ask(made.chat)), [{ error: 'No folder is open.' }]);
  }
});

test('the page shows that a folder is being opened until the app says it is over or has answered', async () => {
  let answerNow = null;
  const { chat, tell } = rig({ opened: new Promise((resolve) => { answerNow = resolve; }) });
  const opening = chat.open(MODEL, '');
  assert.equal(chat.isOpening(), false);
  tell({ kind: 'opening', isOpening: true });
  assert.equal(chat.isOpening(), true);
  tell({ kind: 'opening', isOpening: false });
  assert.equal(chat.isOpening(), false);
  tell({ kind: 'opening', isOpening: true });
  answerNow({ ok: false, reason: 'cancelled' });
  await opening;
  assert.equal(chat.isOpening(), false);
});

test('a folder that could not be opened at all leaves no sign of being opened', async () => {
  const { chat, tell } = rig({ opened: new Promise((resolve, reject) => { setImmediate(() => reject(new Error('gone'))); }) });
  const opening = chat.open(MODEL, '');
  tell({ kind: 'opening', isOpening: true });
  await assert.rejects(opening, /gone/);
  assert.equal(chat.isOpening(), false);
});

test('the sign of a folder being opened is a line that screen readers say', () => {
  const sign = createOpeningChip({ createElement: () => ({ setAttribute(name, value) { this[name] = value; } }) });
  assert.deepEqual([sign.textContent, sign.role, sign.className], [FOLDER_OPENING, 'status', 'chip tool']);
});

test('asking again while a folder is being opened asks the app once and keeps the sign', async () => {
  let answerNow = null;
  const answers = [new Promise((resolve) => { answerNow = resolve; })];
  const { chat, calls, notes, tell } = rig({ opened: () => answers.pop() || { ok: false, reason: 'busy' } });
  const opening = chat.open(MODEL, '');
  tell({ kind: 'opening', isOpening: true });
  assert.equal(await chat.open(MODEL, ''), false);
  assert.equal(chat.isOpening(), true);
  assert.deepEqual([calls.length, notes], [1, []]);
  answerNow({ ok: true, folder: 'project', isLocal: true, notes: [] });
  assert.equal(await opening, true);
  assert.deepEqual([chat.isOpening(), chat.isOpen()], [false, true]);
  await chat.open(MODEL, '');
  assert.equal(calls.length, 2);
});
