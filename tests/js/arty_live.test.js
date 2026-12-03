'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const logic = require(path.join(__dirname, '..', '..', 'static', 'artyLiveLogic.js'));

const BUSY = { busy: true, delayed: true, reason: 'training', estimate: 'about 3 minutes' };

test('a slow Arty is explained in third person with the estimate', () => {
  const note = logic.artyWaitNote(BUSY, false);
  assert.match(note, /^Arty's GPU is busy training its own model, so replies are slow\./);
  assert.match(note, /A reply would take about 3 minutes\./);
  assert.doesNotMatch(note, /\bmy\b/);
});

test('only an admin is told about Settings > Arty later and answering later', () => {
  assert.match(logic.artyWaitNote(BUSY, true), /Settings > Arty later/);
  for (const notAdmin of [false, undefined, null, 'yes']) {
    const note = logic.artyWaitNote(BUSY, notAdmin);
    assert.doesNotMatch(note, /Arty later|answer later|say yes/, String(notAdmin));
    assert.match(note, /replies are slow\. A reply would take about 3 minutes\.$/);
  }
});

test('no note when Arty is not delayed, and none for an answer that is not an object', () => {
  assert.equal(logic.artyWaitNote({ busy: false, delayed: false }, true), '');
  assert.equal(logic.artyWaitNote({ busy: true, delayed: 'yes' }, true), '');
  assert.equal(logic.artyWaitNote(null, true), '');
  assert.equal(logic.artyWaitNote(undefined, true), '');
});

test('each busy reason has plain words and an unknown one is just busy', () => {
  assert.equal(logic.artyBusyWords('pc_model'), "Arty's GPU is busy with another model");
  assert.equal(logic.artyBusyWords('long_job'), 'Arty is busy with a background task');
  assert.equal(logic.artyBusyWords('surprise'), 'Arty is busy');
  const note = logic.artyWaitNote({ delayed: true }, false);
  assert.equal(note, 'Arty is busy, so replies are slow.');
});

test('only held items that can still be stopped get an undo', () => {
  const items = [{ state: 'waiting' }, { state: 'counting' }, { state: 'running' }, { state: 'done' }, { state: 'failed' },
    { state: 'cancelled' }, null];
  assert.deepEqual(logic.artyHeldToStop(items).map(item => item.state), ['waiting', 'counting']);
  assert.deepEqual(logic.artyHeldToStop(undefined), []);
});

test('a held item is described by what it does and how long is left', () => {
  assert.equal(logic.artyHeldLine({ kind: 'send', summary: 'Email to Robin: lunch', seconds_left: 6.2 }),
    'Sending in 7 s: Email to Robin: lunch');
  assert.equal(logic.artyHeldLine({ kind: 'delete', summary: 'Delete the shopping list', seconds_left: null }),
    'Deleting as soon as the reply ends: Delete the shopping list');
  assert.equal(logic.artyHeldLine({ kind: 'other', summary: '', tool: 'email_send', seconds_left: 0 }),
    'Sending as soon as the reply ends: email_send');
});

test('when a fact was learned reads as a short age', () => {
  const now = 1000000;
  assert.equal(logic.artyLearnedWhen(now - 20, now), 'just now');
  assert.equal(logic.artyLearnedWhen(now - 5 * 60, now), '5 min ago');
  assert.equal(logic.artyLearnedWhen(now - 3 * 3600, now), '3 h ago');
  assert.equal(logic.artyLearnedWhen(now - 2 * 86400, now), '2 d ago');
  assert.equal(logic.artyLearnedWhen(now + 500, now), 'just now');
  assert.equal(logic.artyLearnedWhen(null, now), '');
  assert.equal(logic.artyLearnedWhen('soon', now), '');
});

test('a learned line names how Arty learned it, and says nothing about an unknown source', () => {
  const now = 1000000;
  assert.equal(logic.artyLearnedLine({ learned: now - 120, source: 'chat' }, now), '2 min ago, picked out of a chat');
  assert.equal(logic.artyLearnedLine({ learned: now - 120, source: 'tool' }, now), '2 min ago, saved by Arty with its memory tools');
  assert.equal(logic.artyLearnedLine({ learned: now - 120, source: 'app' }, now), '2 min ago, added from an app');
  assert.equal(logic.artyLearnedLine({ learned: now - 120, source: 'elsewhere' }, now), '2 min ago');
});

test('answer-later statuses are in plain words and only a waiting item can be cancelled', () => {
  assert.equal(logic.artyLaterStatus('waiting'), 'waiting for the GPU');
  assert.equal(logic.artyLaterStatus('expired'), 'dropped after waiting too long');
  assert.equal(logic.artyLaterStatus('odd'), 'odd');
  assert.equal(logic.artyLaterCanCancel({ status: 'waiting' }), true);
  for (const status of ['answering', 'done', 'failed', 'cancelled', 'expired']) {
    assert.equal(logic.artyLaterCanCancel({ status }), false, status);
  }
  assert.equal(logic.artyLaterCanCancel(null), false);
});

test('forget minutes are a whole number from 1 to 1440 and nothing else', () => {
  assert.equal(logic.artyForgetMinutes('10'), 10);
  assert.equal(logic.artyForgetMinutes(' 1440 '), 1440);
  assert.equal(logic.artyForgetMinutes('1'), 1);
  for (const bad of ['0', '1441', '-3', '2.5', '1e3', '', 'ten', '10 minutes', '00001x', null, undefined, '123456']) {
    assert.equal(logic.artyForgetMinutes(bad), null, String(bad));
  }
});

test('the forget result says how many facts went, in the right number, and which names went with them', () => {
  assert.equal(logic.artyForgetSummary({ removed: 0 }, 10), 'Arty had learned nothing in the last 10 minutes.');
  assert.equal(logic.artyForgetSummary({ removed: 1, entities_removed: [] }, 5), 'Forgot 1 fact from the last 5 minutes.');
  assert.equal(logic.artyForgetSummary({ removed: 3, entities_removed: ['Pond'] }, 60),
    'Forgot 3 facts from the last 60 minutes. The name Pond went too.');
  assert.equal(logic.artyForgetSummary({ removed: 3, entities_removed: ['Pond', 'Atlas'] }, 60),
    'Forgot 3 facts from the last 60 minutes. The names Pond, Atlas went too.');
  assert.equal(logic.artyForgetSummary(null, 10), 'Arty had learned nothing in the last 10 minutes.');
});

test('a rating goes to Arty only for an admin, on an Arty reply, in a saved chat', () => {
  const ok = { isAdmin: true, ownTools: true, temporary: false, hasText: true };
  assert.equal(logic.artyCanRateOnArty(ok), true);
  for (const change of [{ isAdmin: false }, { ownTools: false }, { temporary: true }, { hasText: false }, { isAdmin: undefined },
    { ownTools: undefined }]) {
    assert.equal(logic.artyCanRateOnArty({ ...ok, ...change }), false, JSON.stringify(change));
  }
  assert.equal(logic.artyCanRateOnArty({ isAdmin: true, ownTools: true, hasText: true }), true);
});

test('the rating request carries the reply without its cut-off note and the question it answered', () => {
  const list = [
    { role: 'user', content: 'first question' }, { role: 'assistant', content: 'first answer' },
    { role: 'user', content: 'second question' }, { role: 'assistant', content: 'second answer (cut)' },
  ];
  const strip = text => text.replace(' (cut)', '');
  assert.deepEqual(logic.artyRatingRequest(list, list[3], 1, strip), { reply: 'second answer', rating: 'up', message: 'second question' });
  assert.deepEqual(logic.artyRatingRequest(list, list[1], -1, strip), { reply: 'first answer', rating: 'down', message: 'first question' });
});

test('there is no rating request for a user message, a message not in the list or a value that is not up or down', () => {
  const list = [{ role: 'assistant', content: 'hello' }, { role: 'user', content: 'hi' }];
  assert.equal(logic.artyRatingRequest(list, list[1], 1), null);
  assert.equal(logic.artyRatingRequest(list, { role: 'assistant', content: 'hello' }, 1), null);
  assert.equal(logic.artyRatingRequest(list, list[0], 0), null);
  assert.deepEqual(logic.artyRatingRequest(list, list[0], 1), { reply: 'hello', rating: 'up' });
});

test('a shifted list still rates the reply that was clicked, not whatever now sits at its old position', () => {
  const clicked = { role: 'assistant', content: 'the clicked reply', created: 't2' };
  const before = [{ role: 'user', content: 'q1' }, { role: 'assistant', content: 'a1', created: 't1' },
    { role: 'user', content: 'q2' }, clicked];
  const after = before.slice(2);
  assert.equal(before.indexOf(clicked), 3);
  assert.deepEqual(logic.artyRatingRequest(after, clicked, 1), { reply: 'the clicked reply', rating: 'up', message: 'q2' });
  assert.equal(logic.artyRatingRequest(after.slice(0, 1), clicked, 1), null);
});

test('the rating id goes onto the matching message of a fresh copy and nothing else changes, so a reply placed later survives', () => {
  const clicked = { role: 'assistant', content: 'answer', created: 't1', artyRatingId: 12 };
  const fresh = [{ role: 'user', content: 'q', created: 't0' }, { role: 'assistant', content: 'answer', created: 't1', rating: 1 },
    { role: 'user', content: 'q2', created: 't2' }, { role: 'assistant', content: 'a reply the server placed later', created: 't3' }];
  const updated = logic.artyWithRatingId(fresh, clicked);
  assert.equal(updated.length, 4);
  assert.deepEqual(updated[1], { role: 'assistant', content: 'answer', created: 't1', rating: 1, artyRatingId: 12 });
  assert.deepEqual(updated[3], fresh[3]);
  assert.deepEqual([updated[0], updated[2]], [fresh[0], fresh[2]]);
  assert.equal(fresh[1].artyRatingId, undefined);
});

test('a taken-back rating removes the id from the matching message', () => {
  const clicked = { role: 'assistant', content: 'answer', created: 't1' };
  const fresh = [{ role: 'assistant', content: 'answer', created: 't1', artyRatingId: 12, rating: 0 }];
  assert.deepEqual(logic.artyWithRatingId(fresh, clicked), [{ role: 'assistant', content: 'answer', created: 't1', rating: 0 }]);
});

test('nothing is saved when no message of the fresh copy matches in role, time and words', () => {
  const clicked = { role: 'assistant', content: 'answer', created: 't1', artyRatingId: 12 };
  assert.equal(logic.artyWithRatingId([{ role: 'assistant', content: 'answer', created: 't9' }], clicked), null);
  assert.equal(logic.artyWithRatingId([{ role: 'assistant', content: 'other', created: 't1' }], clicked), null);
  assert.equal(logic.artyWithRatingId([{ role: 'user', content: 'answer', created: 't1' }], clicked), null);
  assert.equal(logic.artyWithRatingId([], clicked), null);
  assert.equal(logic.artyWithRatingId(null, clicked), null);
});

test('a reopened chat, with the messages as new objects, still finds the clicked reply', () => {
  const clicked = { role: 'assistant', content: 'answer', created: 't1', artyRatingId: 7 };
  const reopened = [{ role: 'user', content: 'q', created: 't0' }, { role: 'assistant', content: 'answer', created: 't1' }];
  assert.equal(logic.artyMatchingIndex(reopened, clicked), 1);
  assert.equal(logic.artyMatchingIndex(reopened, { role: 'assistant', content: 'nope', created: 't1' }), -1);
});

test('one failed poll keeps the last held list and a note, then gives up after a few failures', () => {
  const held = [{ id: 'a', state: 'counting' }];
  let state = logic.artyHeldAfterPoll({ items: [], failures: 0 }, { items: held, failed: false });
  assert.deepEqual([state.items, state.retry, state.note, state.failures], [held, true, '', 0]);
  for (let attempt = 1; attempt <= 4; attempt += 1) {
    state = logic.artyHeldAfterPoll(state, { items: [], failed: true });
    assert.deepEqual([state.items, state.retry, state.failures], [held, true, attempt], `failure ${attempt}`);
    assert.match(state.note, /trying again/);
  }
  state = logic.artyHeldAfterPoll(state, { items: [], failed: true });
  assert.deepEqual([state.items, state.retry, state.note], [[], false, '']);
});

test('a good poll after a failure clears the failures, and an empty good poll stops polling', () => {
  const held = [{ id: 'a', state: 'counting' }];
  const failed = logic.artyHeldAfterPoll({ items: held, failures: 0 }, { items: [], failed: true });
  const back = logic.artyHeldAfterPoll(failed, { items: held, failed: false });
  assert.deepEqual([back.failures, back.retry, back.note], [0, true, '']);
  const empty = logic.artyHeldAfterPoll(back, { items: [], failed: false });
  assert.deepEqual([empty.items, empty.retry], [[], false]);
  assert.equal(logic.artyHeldAfterPoll({ items: [], failures: 0 }, { items: [], failed: true }).retry, false);
});

test('a failed memory action is named in plain words', () => {
  assert.equal(logic.artyActionFailure('forget-recent', 502), "Arty couldn't forget those minutes (error 502)");
  assert.equal(logic.artyActionFailure('delete', 404), "Arty couldn't remove that (error 404)");
  assert.equal(logic.artyActionFailure('add', 503), "Arty couldn't add that (error 503)");
  assert.equal(logic.artyActionFailure('edit', 409), "Arty couldn't change that (error 409)");
  assert.equal(logic.artyActionFailure('odd', 500), "Arty couldn't do that (error 500)");
});
