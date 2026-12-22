const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const { createModelRelay, SIGN_IN } = require('../src/modelRelay');
const { says, sse } = require('./fixtures/folderRig');

const CHOICE = { endpointId: 'home', model: 'little-model' };
const GUARD = { check: () => ({ ok: true, relative: '.' }), checkPattern: () => ({ ok: true }) };

async function startedRelay(t, { complete = async () => says('hi')(), getChoice = () => CHOICE } = {}) {
  const sent = [];
  const relay = createModelRelay({ guard: GUARD, approveCommand: async () => false, getChoice, complete: async (body, signal) => { sent.push(body); return complete(body, signal); } });
  const { url, key } = await relay.start();
  t.after(() => relay.close());
  const post = (body, headers = {}) => fetch(`${url}/chat/completions`, { method: 'POST', headers: { authorization: `Bearer ${key}`, ...headers }, body: typeof body === 'string' ? body : JSON.stringify(body) });
  return { url, key, sent, post, relay };
}

const QUESTION = { model: 'other', stream: true, messages: [{ role: 'user', content: 'hi' }] };

test('only the holder of the key gets an answer', async (t) => {
  const { url, sent, post } = await startedRelay(t);
  for (const headers of [{ authorization: '' }, { authorization: 'Bearer wrong' }, { origin: 'https://starfire.example.com' }]) {
    assert.equal((await post(QUESTION, headers)).status, 403);
  }
  assert.equal((await fetch(`${url}/models`)).status, 403);
  assert.deepEqual(sent, []);
});

test('a page that rebinds its own name to this computer is refused', async (t) => {
  const { url, key } = await startedRelay(t);
  const status = await new Promise((resolve) => {
    http.get(`${url}/models`, { headers: { host: 'evil.example', authorization: `Bearer ${key}` } }, (response) => { response.resume(); resolve(response.statusCode); });
  });
  assert.equal(status, 403);
});

test('the helper cannot pick the model or add its own fields', async (t) => {
  const { sent, post } = await startedRelay(t);
  const answered = await post({ ...QUESTION, model: 'far/expensive', temperature: 0.2, user: 'x', tools: [] });
  assert.match(await answered.text(), /"content":"hi"/);
  assert.deepEqual(sent, [{ model: 'home/little-model', stream: true, messages: QUESTION.messages, temperature: 0.2 }]);
});

test('nothing is answered between questions, and only streamed chats are', async (t) => {
  assert.equal((await (await startedRelay(t, { getChoice: () => null })).post(QUESTION)).status, 409);
  const { url, key, post } = await startedRelay(t);
  assert.equal((await post({ ...QUESTION, stream: false })).status, 400);
  assert.equal((await post('{')).status, 400);
  assert.equal((await fetch(`${url}/embeddings`, { method: 'POST', headers: { authorization: `Bearer ${key}` } })).status, 404);
  assert.equal((await (await fetch(`${url}/models`, { headers: { authorization: `Bearer ${key}` } })).json()).data[0].id, 'starfire');
});

test('a lost sign-in, a refusal and a dead server are told in plain words and never as a wrong key', async (t) => {
  const cases = [
    [async () => new Response('{}', { status: 401 }), SIGN_IN],
    [async () => new Response('<html>', { headers: { 'content-type': 'text/html' } }), SIGN_IN],
    [async () => Response.json({ error: { message: 'too many replies' } }, { status: 429 }), 'too many replies'],
    [async () => { throw new Error('secret internals'); }, 'could not be reached'],
  ];
  for (const [complete, wanted] of cases) {
    const answered = await (await startedRelay(t, { complete })).post(QUESTION);
    assert.equal(answered.status, 502);
    assert.ok((await answered.json()).error.message.includes(wanted), wanted);
  }
});

test('an error in the middle of a reply ends it as an error', async (t) => {
  const { post } = await startedRelay(t, { complete: async () => sse({ choices: [{ delta: { content: 'a' } }] }, { error: { message: 'the model fell over' } }) });
  const text = await (await post(QUESTION)).text();
  assert.match(text, /the model fell over/);
  assert.doesNotMatch(text, /\[DONE\]|finish_reason":"stop/);
});

test('events cut at any byte are still read', async (t) => {
  const bytes = new TextEncoder().encode(`data: ${JSON.stringify({ choices: [{ delta: { content: 'h\u00e9' }, finish_reason: 'stop' }] })}\r\n\r\ndata: [DONE]\r\n\r\n`);
  const body = new ReadableStream({ start(controller) { bytes.forEach((byte) => controller.enqueue(Uint8Array.of(byte))); controller.close(); } });
  const { post } = await startedRelay(t, { complete: async () => new Response(body, { headers: { 'content-type': 'text/event-stream' } }) });
  assert.match(await (await post(QUESTION)).text(), /h\u00e9/);
});
