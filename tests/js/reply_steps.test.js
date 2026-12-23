'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const logic = require('../../static/replyStepsLogic.js');
const { newPage, PageElement } = require('./page_scripts.js');

const STEP = { id: 1, kind: 'search', label: 'Searched the web', state: 'done', start_ms: 0, ms: 1200, detail: 'lighthouse' };

function listAt(clock) {
  return logic.createStepList({ now: () => clock.now });
}

test('a step seen before takes the place of the earlier one', () => {
  const list = listAt({ now: 0 });
  list.take({ step: { ...STEP, state: 'running', ms: null, label: 'Searching the web' }, ms: 1 });
  list.take({ step: STEP, ms: 2 });
  assert.deepEqual(list.steps().map(step => step.label), ['Searched the web']);
});

test('a whole list takes the place of everything before it', () => {
  const list = listAt({ now: 0 });
  list.take({ step: { ...STEP, id: 7 }, ms: 1 });
  list.take({ steps: { steps: [STEP], ms: 14000 } });
  assert.deepEqual([list.steps().map(step => step.id), list.record().ms], [[1], 14000]);
});

test('a reply stopped half way keeps its open step as stopped, with the time it took', () => {
  const clock = { now: 1000 };
  const list = listAt(clock);
  list.take({ step: { ...STEP, state: 'running', ms: null, start_ms: 500 }, ms: 500 });
  clock.now = 4000;
  const kept = list.record();
  assert.deepEqual([kept.ms, kept.steps[0].state, kept.steps[0].ms], [3000, 'stopped', 2500]);
});

test('a reply without any step keeps none', () => assert.equal(listAt({ now: 0 }).record(), null));

test('a rejoined reply counts on from when it began', () => {
  const clock = { now: 50000 };
  const list = logic.createStepList({ now: () => clock.now, earlierMs: 9000 });
  clock.now += 1000;
  assert.equal(list.elapsed(), 10000);
});

test('a link opens only on http and https, and its host comes from the address itself', () => {
  for (const url of ['javascript:alert(1)', 'data:text/html,x', 'file:///x', 'not an address', undefined, 4]) {
    assert.equal(logic.stepLink({ url, title: 'x' }), null);
  }
  const step = logic.usableStep({ ...STEP, pages: [{ site: 'bank.example', title: 'Bank', url: 'https://other.example/x' }, { url: 'javascript:1' }] });
  assert.deepEqual(step.pages, [{ site: 'other.example', title: 'Bank', url: 'https://other.example/x' }]);
});

test('saved steps in a wrong shape are left out instead of breaking the chat', () => {
  for (const raw of [undefined, null, 5, {}, { steps: 'x' }, { steps: [null, 3, { label: 'no id' }] }]) {
    assert.deepEqual(logic.usableSteps(raw).steps, []);
  }
  assert.equal(logic.usableStep({ id: 1, state: 'toString', label: 5 }).state, 'done');
});

test('the finished line says how long the reply took', () => {
  assert.deepEqual([200, 14200, 65000].map(logic.workedForText), ['Worked for 1s', 'Worked for 14s', 'Worked for 1m 5s']);
});

test('a step in a folder shows only that it was done or not, never the command', () => {
  const list = listAt({ now: 0 });
  ['Run deploy --token=abc (not done)', 'Read a.txt (done)', 'a note'].forEach(text => list.takeFolderStep(text));
  assert.deepEqual(list.steps().map(step => step.state), ['failed', 'done']);
  assert.doesNotMatch(JSON.stringify(list.steps()), /token|a\.txt/);
});

test('the page asks for the steps, and never sends saved steps back to a model', async () => {
  const page = newPage({ $: () => new PageElement() });
  page.load('chatSend.js');
  let sent = null;
  Object.assign(page, {
    crypto: {}, newTurnId: () => 't1', clearFollowUps() {}, showArtyWait() {}, isFolderOpenHere: () => false,
    desktopScreenOffered: async () => false, desktopBrowserOffered: async () => false, desktopControlForThisChat: async () => ({}),
    appendMessageRow: () => ({ content: {}, row: { classList: { add() {} } }, actions: {} }), addActionButtons() {},
    persistSession: async () => {}, beginTurn: () => ({ turnId: 't1', stopped: false }), sideChatContext: (side, list) => list,
    chatOptions: () => ({}), modelHasOwnTools: () => false, enabledMcpServers: [], enabledBuiltinTools: [], switchedOnToolsField: () => ({}),
    composerHoldsUntrustedText: false, composerUndoHoldsUntrustedText: false, sentSeconds: () => null,
    withAnswersTold: list => list, withoutCutOffNote: text => text,
    messages: [{ role: 'user', content: 'q' }, { role: 'assistant', content: 'a', stepList: { ms: 1, steps: [STEP] } }],
    streamReply: ({ open }) => open(null), fetch: async (url, options) => { sent = JSON.parse(options.body); },
  });
  await page.sendWhileBusy('next', { id: 'm', endpoint_id: 'e' }, {});
  assert.equal(sent.show_steps, true);
  assert.doesNotMatch(JSON.stringify(sent.messages), /lighthouse/);
});

test('a reply found running shows the time the server says it has been going', () => {
  const page = newPage({ $: () => new PageElement(), messages: [{ role: 'user', content: 'q' }] });
  page.load('replyFollow.js', 'chatSend.js');
  let asked = null;
  Object.assign(page, { beginTurn: () => ({}), currentModel: () => null, autoModelEntry: () => null, streamReply: sent => { asked = sent; } });
  page.followSession({ running_reply: { id: 'r1', reply_index: 1 }, running_reply_ms: 2500 });
  assert.equal(asked.earlierMs, 2500);
});

test('a joined reply starts its line at the time it was given', async () => {
  const given = [];
  const page = newPage({ $: () => new PageElement(), showTypingIndicator: () => ({ remove() {} }), modelDisplayName: () => 'm' });
  page.load('chatSend.js');
  page.showLiveSteps = (output, index, earlierMs) => { given.push([index, earlierMs]); throw new Error('far enough'); };
  await assert.rejects(page.streamReply({ turn: {}, model: {}, aiIdx: 1, earlierMs: 2500 }), /far enough/);
  assert.deepEqual(given, [[1, 2500]]);
});

test('a million hostile characters do not hold up the page', () => {
  const list = listAt({ now: 0 });
  const started = performance.now();
  for (const shape of ['a', '(', '(not done', '(done) ', ' ', ')', '://', '%', '\u{1F600}', '\u200b']) {
    const hostile = shape.repeat(Math.ceil(1000000 / shape.length));
    logic.usableStep({ ...STEP, label: hostile, detail: hostile, pages: [{ url: 'https://sea.example/' + hostile, title: hostile }] });
    list.takeFolderStep(hostile);
  }
  assert.ok(performance.now() - started < 5000);
});

test('a long chat is scrolled to its newest message once, not once for every row', () => {
  const page = newPage({
    $: () => null, document: { createElement: tag => new PageElement(tag), addEventListener() {}, getElementById: () => null, body: new PageElement() },
    messages: Array.from({ length: 100 }, (_, n) => ({ role: n % 2 ? 'assistant' : 'user', content: 'm' })),
    escapeHtml: text => text, messageStamp: () => '', showOpenApprovals() {}, showOpenQuestions() {},
    scheduleContextRefresh() {},
  });
  const rows = [];
  const scrolledAt = [];
  page.output.querySelectorAll = () => [];
  page.output.appendChild = row => rows.push(row);
  Object.defineProperty(page.output, 'scrollTop', { set() { scrolledAt.push(rows.length); } });
  page.load('chatMessages.js');
  Object.assign(page, { renderAiContent() {}, addActionButtons() {}, showChatStats() {} });
  page.rerenderAll();
  assert.deepEqual([rows.length, scrolledAt], [100, [100]]);
  page.appendMessageRow('user', 100, null, []);
  assert.deepEqual(scrolledAt, [100, 101]);
});
