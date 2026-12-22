'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const context = require(path.join(__dirname, '..', '..', 'static', 'chatContextLogic.js'));

function breakdown(extra = {}) {
  return {
    tokens: { instructions: 200, tools: 1500, messages: 2300, total: 4000 },
    window: 8000, window_source: 'chat setting', budget: 8000, share: 0.5, summarise_from_tokens: 6400,
    summarise_suggested: false, trims_at_tokens: 7488, messages_left_out: 0, compactable_messages: 6,
    compactions_kept: 0, compactions_limit: 5,
    ...extra,
  };
}

test('each part is listed in order with a short token count', () => {
  const view = context.contextView(breakdown());
  assert.deepEqual(view.rows.map(row => [row.key, row.text]), [
    ['instructions', '200 tok'], ['tools', '1.5K tok'], ['messages', '2.3K tok'],
  ]);
  assert.equal(view.headline, '4K tok used of the 8K each prompt is cut to fit (50%)');
  assert.equal(view.percent, 50);
  assert.equal(view.state, 'ok');
});

test('an unknown window still shows the budget the prompt is cut to', () => {
  const view = context.contextView(breakdown({ window: null, window_source: 'unknown', budget: 8192, share: 0.25, summarise_from_tokens: 6554 }));
  assert.equal(view.percent, 25);
  assert.match(view.notes.join(' '), /window size is not known, so prompts are cut to fit 8.2K/);
});

test('a window larger than the budget is named separately and the percentage uses the budget', () => {
  const view = context.contextView(breakdown({ window: 32768, window_source: 'last reply', budget: 8192, share: 0.37 }));
  assert.equal(view.percent, 37);
  assert.match(view.notes.join(' '), /own window is 33K \(last reply\), but prompts are cut to fit 8.2K/);
});

test('the state turns nearly full and over as the share grows', () => {
  assert.equal(context.contextView(breakdown({ share: 0.9 })).state, 'nearly-full');
  assert.equal(context.contextView(breakdown({ share: 1.4 })).state, 'over');
  assert.equal(context.contextView(breakdown({ share: 1.4 })).percent, 100);
});

test('compacting is offered only when there are older messages and undo only when one is kept', () => {
  assert.equal(context.contextView(breakdown()).canCompact, true);
  assert.equal(context.contextView(breakdown({ compactable_messages: 0 })).canCompact, false);
  assert.equal(context.contextView(breakdown()).canUndo, false);
  assert.equal(context.contextView(breakdown({ compactions_kept: 2 })).canUndo, true);
});

test('left out messages are counted in plain words', () => {
  const one = context.contextView(breakdown({ messages_left_out: 1 })).notes.join(' ');
  const many = context.contextView(breakdown({ messages_left_out: 3 })).notes.join(' ');
  assert.match(one, /1 older message is too long/);
  assert.match(many, /3 older messages are too long/);
});

test('the summarise point is stated and says nothing happens by itself', () => {
  const notes = context.contextView(breakdown()).notes.join(' ');
  assert.match(notes, /from about 6.4K tok/);
  assert.match(notes, /Nothing is summarised on its own/);
});

test('the request body with no chat parameters set does not throw and leaves options out', () => {
  const model = { endpoint_id: 'e1', id: 'm1' };
  const body = context.contextRequestBody(model, undefined, '', new Set(['s']), new Set(['manage_notes']), false, false);
  assert.deepEqual(body, { endpoint_id: 'e1', model: 'm1', system: '', enabled_mcp_servers: ['s'], enabled_builtin_tools: ['manage_notes'] });
  assert.deepEqual(context.contextRequestBody(model, {}, 'x', new Set(), new Set(), false, false).system, 'x');
  assert.equal('options' in context.contextRequestBody(model, {}, '', new Set(), new Set(), false, false), false);
});

test('the request body carries chosen options, drops tools for a model with its own and names no model for auto', () => {
  const model = { endpoint_id: 'e1', id: 'm1' };
  const own = context.contextRequestBody(model, { num_ctx: 4096 }, 'sys', new Set(['s']), new Set(['t']), true, false);
  assert.deepEqual(own.options, { num_ctx: 4096 });
  assert.deepEqual([own.enabled_mcp_servers, own.enabled_builtin_tools], [[], []]);
  const auto = context.contextRequestBody(model, undefined, '', new Set(), new Set(), false, true);
  assert.equal('model' in auto, false);
});

test('compacting keeps messages that arrived after the ones that were summarised', () => {
  const local = ['a', 'b', 'c', 'd', 'e', 'new'].map(content => ({ content }));
  const merged = context.messagesAfterCompact(local, 2, { content: 'summary' });
  assert.deepEqual(merged.map(m => m.content), ['summary', 'c', 'd', 'e', 'new']);
});

test('undoing keeps messages that arrived after the summary', () => {
  const local = ['summary', 'c', 'new'].map(content => ({ content }));
  const merged = context.messagesAfterUndo(local, [{ content: 'a' }, { content: 'b' }]);
  assert.deepEqual(merged.map(m => m.content), ['a', 'b', 'c', 'new']);
});

test('the compaction cap is stated once something is kept', () => {
  assert.match(context.contextView(breakdown({ compactions_kept: 1 })).notes.join(' '), /last 5 compactions are kept/);
  assert.doesNotMatch(context.contextView(breakdown()).notes.join(' '), /compactions are kept/);
});
