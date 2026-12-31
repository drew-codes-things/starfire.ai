'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const staticDir = path.join(__dirname, '..', '..', 'static');
const logic = require(path.join(staticDir, 'uiLogic.js'));

function recordingPost(outcome = { ok: true, status: 200 }) {
  const calls = [];
  const post = async (url, options) => {
    calls.push([url, options.method]);
    if (outcome instanceof Error) throw outcome;
    return outcome;
  };
  return { calls, post };
}

test('the stop button is announced to screen readers as "Stop response"', () => {
  const button = /<button[^>]*id="stopBtn"[^>]*>/.exec(fs.readFileSync(path.join(staticDir, 'index.html'), 'utf8'))[0];
  assert.match(button, /aria-label="Stop response"/);
  assert.match(button, /title="Stop response \(Esc\)"/);
});

test('a stop before the server has named the reply stops the turn by its own id', async () => {
  const { calls, post } = recordingPost();
  const turn = logic.createReplyTurn({ turnId: 'turn 1', post });
  assert.equal(turn.stopped, false);
  assert.equal(await turn.stop(), '');
  assert.equal(turn.stopped, true);
  assert.equal(turn.signal.aborted, true);
  assert.deepEqual(calls, [['/api/chat/turns/turn%201/stop', 'POST']]);
});

test('a stop made while the page is still preparing the message is already on record when the next step looks', async () => {
  const { post } = recordingPost();
  const turn = logic.createReplyTurn({ turnId: 't', post });
  const preparing = (async () => {
    await Promise.resolve();
    return turn.stopped;
  })();
  turn.stop();
  assert.equal(await preparing, true);
  assert.equal(turn.signal.aborted, true);
});

test('once the server has named the reply, the stop goes to that reply', async () => {
  const { calls, post } = recordingPost();
  const turn = logic.createReplyTurn({ turnId: 't', post });
  turn.setReplyId('run/9');
  await turn.stop();
  assert.deepEqual(calls, [['/api/chat/replies/run%2F9/stop', 'POST']]);
});

test('a rejoined reply is stopped by its reply id', async () => {
  const { calls, post } = recordingPost();
  await logic.createReplyTurn({ replyId: 'r1', post }).stop();
  assert.deepEqual(calls, [['/api/chat/replies/r1/stop', 'POST']]);
});

test('a turn with no server side, such as a continue, only aborts the stream', async () => {
  const { calls, post } = recordingPost();
  const turn = logic.createReplyTurn({ post });
  assert.equal(await turn.stop(), '');
  assert.equal(turn.signal.aborted, true);
  assert.deepEqual(calls, []);
});

test('a stop the server refuses is reported with the server reason', async () => {
  const refused = { ok: false, status: 404, json: async () => ({ detail: 'that reply is no longer kept' }) };
  const turn = logic.createReplyTurn({ replyId: 'r', post: recordingPost(refused).post });
  assert.equal(await turn.stop(), 'could not stop the reply on the server: that reply is no longer kept');
});

test('a refused stop with no reason falls back to the status', async () => {
  const refused = { ok: false, status: 502, json: async () => { throw new Error('not json'); } };
  const turn = logic.createReplyTurn({ turnId: 't', post: recordingPost(refused).post });
  assert.equal(await turn.stop(), 'could not stop the reply on the server: server error 502');
});

test('a stop that never reaches the server is reported', async () => {
  const turn = logic.createReplyTurn({ turnId: 't', post: recordingPost(new Error('offline')).post });
  assert.equal(await turn.stop(), 'could not stop the reply on the server: offline');
  assert.equal(turn.signal.aborted, true);
});

test('each turn has its own stop state, so stopping one never marks the next as stopped', async () => {
  const { post } = recordingPost();
  const first = logic.createReplyTurn({ turnId: 'a', post });
  await first.stop();
  const second = logic.createReplyTurn({ turnId: 'b', post });
  assert.equal(second.stopped, false);
  assert.equal(second.signal.aborted, false);
});

test('a turn id can be built where crypto.randomUUID does not exist, as on plain HTTP', () => {
  const insecurePage = { getRandomValues: bytes => bytes.fill(171) };
  const id = logic.newTurnId(insecurePage);
  assert.equal(id, 'ab'.repeat(16));
  assert.ok(id.length <= 64);
});

test('turn ids differ between sends', () => {
  const nodeCrypto = require('node:crypto').webcrypto;
  const withoutRandomUuid = { getRandomValues: bytes => nodeCrypto.getRandomValues(bytes) };
  assert.notEqual(logic.newTurnId(withoutRandomUuid), logic.newTurnId(withoutRandomUuid));
});

test('a step that throws before streaming releases the composer instead of leaving it busy', async () => {
  let busy = true;
  const failures = [];
  await logic.releasingOnFailure(async () => { throw new TypeError('no randomUUID'); }, failure => {
    busy = false;
    failures.push(failure.message);
  });
  assert.equal(busy, false);
  assert.deepEqual(failures, ['no randomUUID']);
});

test('a send that succeeds keeps its result and never releases', async () => {
  let released = false;
  const result = await logic.releasingOnFailure(async () => 'sent', () => { released = true; });
  assert.equal(result, 'sent');
  assert.equal(released, false);
});

test('leaving a reply ends the reading only once the server keeps it, and never asks the server to stop', async () => {
  const { calls, post } = recordingPost();
  const turn = logic.createReplyTurn({ turnId: 't', post });
  turn.leave();
  assert.equal(turn.signal.aborted, false);
  turn.setReplyId('r1');
  assert.deepEqual([turn.signal.aborted, turn.stopped], [true, false]);
  const temporary = logic.createReplyTurn({ turnId: 't', isTemporary: true, post });
  temporary.leave();
  assert.equal(temporary.signal.aborted, true);
  assert.deepEqual(calls, []);
});
