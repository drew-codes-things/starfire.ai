'use strict';

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

const { PageElement, newPage } = require('./page_scripts.js');

const staticDir = path.join(__dirname, '..', '..', 'static');
const follow = require(path.join(staticDir, 'replyFollow.js'));
const asked = { role: 'user', content: 'q' };
const reply = { role: 'assistant', content: 'a' };

test('another tab adopts the chat only when the server is further along', () => {
  assert.strictEqual(follow.shouldAdopt([asked], { messages: [asked, reply] }), true);
  assert.strictEqual(follow.shouldAdopt([asked, reply], { messages: [asked, reply] }), false);
  assert.strictEqual(follow.shouldAdopt([asked, reply], { messages: [asked] }), false);
  assert.strictEqual(follow.shouldAdopt([{ role: 'user', content: 'edited here' }], { messages: [asked, reply] }), false);
  assert.strictEqual(follow.shouldAdopt([asked], { messages: [asked], running_reply: { reply_index: 1 } }), true);
});

test('a cut short reply keeps the text already shown and still says it was cut short', () => {
  const server = [asked, { role: 'assistant', content: follow.CUT_SHORT_NOTE, cutShort: true }];
  const placed = follow.withPartialText(server, 1, 'half an ans')[1];
  assert.strictEqual(placed.content, 'half an ans\n\n' + follow.CUT_SHORT_NOTE);
  assert.strictEqual(placed.cutShort, true);
  assert.deepStrictEqual(follow.withPartialText([asked, reply], 1, 'half'), [asked, reply]);
});

test('the page says cut short in the same words as the server', () => {
  const server = fs.readFileSync(path.join(staticDir, '..', 'server_configs', 'reply_keeping.py'), 'utf8');
  assert.ok(server.includes(`CUT_SHORT_NOTE = "${follow.CUT_SHORT_NOTE}"`));
});

test('a stream that ends without done is never saved as a finished reply', () => {
  const send = fs.readFileSync(path.join(staticDir, 'chatSend.js'), 'utf8');
  const [stopped, check] = ['if (stoppedElsewhere) throw', '!turn.stopped && !sawDone'].map(text => send.indexOf(text));
  assert.ok(stopped > 0 && stopped < check && check < send.indexOf('messages[aiIdx] = assistantMessage('));
});

const settled = (ms = 5) => new Promise(resolve => setTimeout(resolve, ms));

function pageWith(session, overrides = {}) {
  const fetched = [];
  const page = newPage({
    messages: [asked],
    fetch: async (url, options = {}) => {
      fetched.push([options.method || 'GET', url]);
      return { ok: true, status: 200, json: async () => (typeof session === 'function' ? session() : session) };
    },
    ...overrides,
  });
  page.load('replyFollow.js');
  page.fetched = fetched;
  page.followed = [];
  page.followRunningReply = running => { if (running) page.followed.push(running); };
  return page;
}

test('coming back to a tab never throws away an open edit', async () => {
  const page = pageWith({ messages: [asked, reply] });
  const edit = new PageElement('textarea');
  edit.className = 'edit-textarea';
  page.output.appendChild(edit);
  await page.catchUpWithServer();
  assert.deepStrictEqual(page.output.childNodes, [edit]);
  assert.deepStrictEqual(page.messages, [asked]);
  edit.remove();
  await page.catchUpWithServer();
  assert.deepStrictEqual([...page.messages], [asked, reply]);
});

test('a page that is busy or in a temporary chat does not catch up', async () => {
  for (const state of [{ busy: true }, { isTemporaryChat: () => true }, { currentSessionId: null }]) {
    const page = pageWith({ messages: [asked, reply] }, state);
    await page.catchUpWithServer({ replace: true });
    assert.deepStrictEqual(page.fetched, []);
    assert.deepStrictEqual(page.messages, [asked]);
  }
});

test('a page that became busy or moved to another chat while asking keeps what it shows', async () => {
  for (const change of [page => { page.busy = true; }, page => { page.currentSessionId = 'chat-2'; }]) {
    const page = pageWith({ messages: [asked, reply] });
    const catchingUp = page.catchUpWithServer();
    change(page);
    await catchingUp;
    assert.deepStrictEqual(page.messages, [asked]);
  }
});

test('a tab opened while the checks still run follows the reply once it starts', async () => {
  const running = { id: 'run-1', reply_index: 1 };
  const answers = [{ messages: [asked], running_reply: null, reply_expected: true },
    { messages: [asked], running_reply: null, reply_expected: true },
    { messages: [asked], running_reply: running, reply_expected: false }];
  const timers = [];
  const page = pageWith(() => answers.shift(), { setTimeout: callback => timers.push(callback), clearTimeout() {} });
  await page.catchUpWithServer();
  assert.strictEqual(timers.length, 1);
  await timers.shift()();
  await settled();
  await timers.shift()();
  await settled();
  assert.deepStrictEqual(page.followed, [running]);
  assert.strictEqual(timers.length, 0);
});

test('a dropped connection to a reply that another server process still writes is waited for, not saved over', async () => {
  const page = pageWith({ messages: [asked], running_reply: null, reply_expected: true });
  const waiting = [];
  page.setTimeout = callback => waiting.push(callback);
  let saves = 0;
  page.persistSession = async () => { saves += 1; };
  await page.recoverBrokenReply(1, 'half');
  waiting.shift()();
  assert.strictEqual(saves, 0);
  assert.strictEqual(waiting.length, 1);
});

test('a connection that drops for a chat that was left says nothing in the new chat', async () => {
  const page = pageWith({}, { fetch: async () => { page.currentSessionId = null; throw new Error('offline'); } });
  await page.recoverBrokenReply(1, 'half');
  assert.deepStrictEqual(page.output.childNodes.length, 0);
});

test('a stopped reply without a session id never lands in the chat begun after it', async () => {
  for (const leaves of [true, false]) {
    let fail;
    const turn = { signal: { aborted: true } };
    const page = pageWith({}, { currentSessionId: null, currentTurn: turn, fetch: () => new Promise((_, no) => { fail = no; }) });
    let kept = 0;
    const recovering = page.recoverBrokenReply(1, 'half', () => { kept += 1; });
    if (leaves) page.messages = [];
    fail(new Error('gone'));
    await recovering;
    assert.strictEqual(kept, leaves ? 0 : 1);
  }
});

test('a reloaded chat without a session id never takes the place of the chat begun after it', async () => {
  let answer;
  const page = pageWith({}, { currentSessionId: null, fetch: () => new Promise(done => { answer = done; }) });
  page.persistSession = async () => {};
  const recovering = page.recoverBrokenReply(1, 'half');
  page.messages = [];
  answer({ ok: true, json: async () => ({ messages: [asked, reply] }) });
  await recovering;
  assert.deepStrictEqual([...page.messages], []);
});

test('a reloaded chat that cannot be saved is still the chat that is shown, and is looked at again later', async () => {
  const page = pageWith({ messages: [asked, reply] });
  const waiting = [];
  page.setTimeout = callback => waiting.push(callback);
  page.persistSession = async () => { throw new Error('offline'); };
  await page.recoverBrokenReply(1, 'half');
  assert.strictEqual(page.output.childNodes.length, 1);
  assert.strictEqual(waiting.length, 1);
});
