const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const { createModelRelay, SIGN_IN } = require('../src/modelRelay');
const { calls, says, sse } = require('./fixtures/folderRig');

const CHOICE = { endpointId: 'home', model: 'little-model' };
const GUARD = { check: () => ({ ok: true, relative: '.' }), checkPattern: () => ({ ok: true }) };

async function startedRelay(t, { complete = async () => says('hi')(), getChoice = () => CHOICE, ...told } = {}) {
  const sent = [];
  const carriedOn = [];
  const relay = createModelRelay({ guard: GUARD, approveCommand: async () => false, getChoice, ...told, complete: async (body, signal, carriesOn) => { sent.push(body); carriedOn.push(carriesOn); return complete(body, signal); } });
  const { url, key } = await relay.start();
  t.after(() => relay.close());
  const post = (body, headers = {}) => fetch(`${url}/chat/completions`, { method: 'POST', headers: { authorization: `Bearer ${key}`, ...headers }, body: typeof body === 'string' ? body : JSON.stringify(body) });
  return { url, key, sent, carriedOn, post, relay };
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
    [async () => Response.json({ error: { message: 'the model fell over' } }, { status: 500 }), 'the model fell over'],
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

function limited(message, retryAfter) {
  return async () => Response.json({ error: { message } }, { status: 429, headers: retryAfter ? { 'retry-after': retryAfter } : {} });
}

test('a short limit is handed on with its waiting time and told in one plain line', async (t) => {
  const told = [];
  const { post } = await startedRelay(t, { complete: limited('20 model replies a minute', '12'), onProblem: (text) => told.push(text) });
  const answered = await post(QUESTION);
  assert.equal(answered.status, 429);
  assert.equal(answered.headers.get('retry-after'), '12');
  assert.deepEqual(told, ['starfire is at a limit for the moment. This waits 12 seconds, then it goes on by itself.']);
});

test('a limit of a whole minute is still waited for', async (t) => {
  const answered = await (await startedRelay(t, { complete: limited('20 model replies a minute', '60') })).post(QUESTION);
  assert.equal(answered.status, 429);
  assert.equal(answered.headers.get('retry-after'), '60');
});

test('a limit without a readable waiting time stays a limit', async (t) => {
  for (const retryAfter of ['', 'soon', '-5', '1.5', '5 s', 'in 5', '1e1', '12345678', 'Sat, 02 Jan 2027 10:00:00 GMT']) {
    const answered = await (await startedRelay(t, { complete: limited('too many replies', retryAfter) })).post(QUESTION);
    assert.equal(answered.status, 429);
    assert.equal(answered.headers.get('retry-after'), null);
    assert.equal((await answered.json()).error.message, 'too many replies');
  }
});

test('a daily limit is not waited for and says when it goes on', async (t) => {
  for (const [seconds, wanted] of [['61', '2 minutes'], ['3600', '1 hour'], ['18660', '5 hours 11 minutes'], ['9999999', '2777 hours 47 minutes']]) {
    const answered = await (await startedRelay(t, { complete: limited('the count starts again at midnight UTC', seconds) })).post(QUESTION);
    assert.equal(answered.status, 403);
    assert.equal(answered.headers.get('retry-after'), null);
    assert.equal((await answered.json()).error.message, `the count starts again at midnight UTC. It goes on in ${wanted}.`);
  }
});

test('a step names the reply it carries on, whatever ids the model gave its calls', async (t) => {
  let given = 0;
  const complete = async () => {
    given += 1;
    const reply = calls(['read_file', { path: 'a.txt' }])();
    reply.headers.set('x-starfire-reply', `reply-${given}`);
    return reply;
  };
  const { post, carriedOn } = await startedRelay(t, { complete });
  const callIn = async (answered) => /"id":"(call_[0-9a-f]+)"/.exec(await answered.text())[1];
  const result = (id) => ({ ...QUESTION, messages: [...QUESTION.messages, { role: 'assistant', content: null, tool_calls: [{ id, function: { name: 'read_file', arguments: '{}' } }] }, { role: 'tool', tool_call_id: id, content: 'one' }] });
  const first = await callIn(await post(QUESTION));
  const second = await callIn(await post(QUESTION));
  await (await post(result(first))).text();
  await (await post(result(second))).text();
  await (await post(result('call_made_up'))).text();
  await (await post({ ...QUESTION, messages: [...result(first).messages, { role: 'user', content: 'more' }] })).text();
  await (await post({ ...QUESTION, messages: [...QUESTION.messages, { role: 'user', content: 'more', tool_call_id: first }] })).text();
  assert.deepEqual(carriedOn, ['', '', 'reply-1', 'reply-2', '', '', '']);
});

test('the start of every answer is told once', async (t) => {
  let answers = 0;
  const complete = async () => sse({ choices: [{ delta: { content: '' } }] }, { choices: [{ delta: { content: 'one ' } }] }, { choices: [{ delta: { content: 'two' }, finish_reason: 'stop' }] });
  const { post } = await startedRelay(t, { complete, onAnswer: () => { answers += 1; } });
  await (await post(QUESTION)).text();
  assert.equal(answers, 1);
  await (await post(QUESTION)).text();
  assert.equal(answers, 2);
});
