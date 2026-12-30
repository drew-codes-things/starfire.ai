'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const logic = require(path.join(__dirname, '..', '..', 'static', 'channelsLogic.js'));

const channel = changes => ({ name: 'Plans', open: false, member: true, unread: 0, muted: false, standing: 'member', ...changes });
const message = changes => ({
  id: 1, kind: 'member', name: 'Ben', mine: false, text: 'hi', thread: 0, replies: 0, deleted: false, state: 'done', note: '', ...changes,
});

test('muted and not joined channels do not count as waiting', () => {
  const channels = [channel({ unread: 2 }), channel({ unread: 5, muted: true }), { name: 'Open', open: true, member: false }];
  assert.equal(logic.waitingCount(channels), 2);
  assert.equal(logic.unreadWords(99), '99+');
});

test('a channel says its state in words', () => {
  assert.equal(logic.channelLabel(channel({ unread: 3, muted: true })), 'Plans, private, 3 unread, muted');
  assert.equal(logic.channelLabel({ name: 'Open', open: true, member: false }), 'Open, open, not joined');
});

test('changes replace, add and keep the order, and replies stay out of the channel', () => {
  const shown = [message({ id: 5 }), message({ id: 7 })];
  const changed = [message({ id: 9 }), message({ id: 5, text: 'new' }), message({ id: 8, thread: 5 }), message({ id: 2 })];
  const next = logic.withChanges(shown, changed, { thread: 0, before: 5 });
  assert.deepEqual(next.map(m => [m.id, m.text]), [[5, 'new'], [7, 'hi'], [9, 'hi']]);
});

test('an open thread takes only its own replies', () => {
  const next = logic.withChanges([message({ id: 5 })], [message({ id: 8, thread: 5 }), message({ id: 9 }), message({ id: 10, thread: 6 })],
    { thread: 5, before: 0 });
  assert.deepEqual(next.map(m => m.id), [5, 8]);
});

test('only new words of others and finished answers are announced', () => {
  const writing = message({ id: 3, kind: 'model', name: 'helper', state: 'writing', text: '' });
  const before = [message({ id: 1 }), writing];
  const after = [message({ id: 1, text: 'edited' }), { ...writing, state: 'done', text: 'answer' }, message({ id: 4, mine: true }),
    message({ id: 5, text: 'new' })];
  assert.deepEqual(logic.messageNews(before, after), ['helper: answer', 'Ben: new']);
  assert.deepEqual(logic.messageNews([], [writing]), []);
});

test('announced words are over once their message was edited, deleted or is not shown', () => {
  const announced = logic.newMessages([], [message({ id: 5 }), message({ id: 6 })]);
  assert.equal(logic.isAnyGone(announced, [message({ id: 5 }), message({ id: 6 }), message({ id: 7 })]), false);
  assert.equal(logic.isAnyGone(announced, [message({ id: 5, replies: 1 }), message({ id: 6 })]), false);
  assert.equal(logic.isAnyGone(announced, [message({ id: 5, edited: 'now' }), message({ id: 6 })]), true);
  assert.equal(logic.isAnyGone(announced, [message({ id: 5 }), message({ id: 6, deleted: true })]), true);
  assert.equal(logic.isAnyGone(announced, [message({ id: 5 })]), true);
  assert.equal(logic.isAnyGone([], []), false);
});

test('people are offered only what they may do', () => {
  assert.deepEqual(logic.messageActions(message(), channel(), false), ['thread']);
  assert.deepEqual(logic.messageActions(message({ mine: true }), channel(), false), ['thread', 'edit', 'delete']);
  assert.deepEqual(logic.messageActions(message(), channel({ standing: 'moderator' }), true), ['delete']);
  assert.deepEqual(logic.messageActions(message({ mine: true, kind: 'model', state: 'writing' }), channel(), false), ['stop']);
  assert.deepEqual(logic.messageActions(message({ mine: true, deleted: true }), channel(), false), []);
});

test('a suggested model name can be addressed', () => {
  assert.equal(logic.suggestedModelName('library/qwen3.5:14b'), 'library-qwen3-5-14b');
});
