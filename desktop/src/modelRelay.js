const http = require('node:http');
const { randomBytes, timingSafeEqual } = require('node:crypto');
const { restoredMessage, withoutWrittenCalls } = require('./standIns');
const { createToolGate } = require('./toolGate');

const LOOPBACK = '127.0.0.1';
const KEY_BYTES = 32;
const MAX_REQUEST_BYTES = 8 * 1024 * 1024;
const MAX_REPLY_CHARS = 8 * 1024 * 1024;
const KEEP_ALIVE_MS = 15000;
const RELAY_MODEL = 'starfire';
const COMPLETIONS_PATH = '/v1/chat/completions';
const MODELS_PATH = '/v1/models';
const PASSED_FIELDS = ['temperature', 'top_p', 'max_tokens', 'max_completion_tokens', 'stop', 'seed', 'tool_choice', 'stream_options'];
const REASONING_FIELDS = ['reasoning', 'reasoning_content', 'thinking'];
const TOOLS_LEFT_OUT_HEADER = 'X-Starfire-Tools-Left-Out';
const REPLY_HEADER = 'X-Starfire-Reply';
const WHOLE_SECONDS = /^\d{1,7}$/;
const LONGEST_WAIT_SECONDS = 60;
const SECONDS_IN_A_MINUTE = 60;
const MINUTES_IN_AN_HOUR = 60;
const LEVELS_WITHOUT_ALL_TOOLS = new Set(['none', 'careful']);
const LENGTH = 'length';
const DONE = '[DONE]';
const SIGN_IN = 'Sign in to starfire in this window, then ask again.';
const UNREACHABLE = 'starfire could not be reached. If it wants you to sign in, sign in to starfire in this window and ask again.';
const BAD_REPLY = 'starfire sent a reply that could not be read.';
const TOO_LONG = 'The reply was too long to check, so it was stopped.';

class RelayProblem extends Error {
  constructor(message, status = 502, headers = {}) {
    super(message);
    this.status = status;
    this.headers = headers;
  }
}

function isSameSecret(given, wanted) {
  const left = Buffer.from(String(given));
  const right = Buffer.from(wanted);
  return left.length === right.length && timingSafeEqual(left, right);
}

function readBody(request) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    request.on('data', (chunk) => {
      size += chunk.length;
      if (size > MAX_REQUEST_BYTES) {
        reject(new RelayProblem('The request is too large.', 413));
        request.destroy();
        return;
      }
      chunks.push(chunk);
    });
    request.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
    request.on('error', reject);
  });
}

async function* eventsIn(body) {
  const decoder = new TextDecoder();
  let waiting = '';
  for await (const chunk of body) {
    waiting += decoder.decode(chunk, { stream: true });
    if (waiting.length > MAX_REPLY_CHARS) throw new RelayProblem(TOO_LONG);
    const lines = waiting.split(/\r?\n/);
    waiting = lines.pop();
    for (const line of lines) {
      if (line.startsWith('data:')) yield line.slice('data:'.length).trim();
    }
  }
  if (waiting.startsWith('data:')) yield waiting.slice('data:'.length).trim();
}

function parsedEvent(event) {
  try {
    return JSON.parse(event);
  } catch (error) {
    throw new RelayProblem(BAD_REPLY);
  }
}

function errorText(value) {
  const error = value && (value.error || value.detail);
  const text = typeof error === 'string' ? error : error && error.message;
  return typeof text === 'string' && text !== '' ? text.slice(0, 500) : '';
}

function inWords(count, unit) {
  return `${count} ${unit}${count === 1 ? '' : 's'}`;
}

function longWaitText(seconds) {
  const minutes = Math.ceil(seconds / SECONDS_IN_A_MINUTE);
  const hours = Math.floor(minutes / MINUTES_IN_AN_HOUR);
  const rest = minutes % MINUTES_IN_AN_HOUR;
  return [hours ? inWords(hours, 'hour') : '', rest ? inWords(rest, 'minute') : ''].filter(Boolean).join(' ');
}

function limitReached(text, retryAfter) {
  if (!WHOLE_SECONDS.test(retryAfter)) return new RelayProblem(text, 429);
  const seconds = Number(retryAfter);
  if (seconds > LONGEST_WAIT_SECONDS) return new RelayProblem(`${text}. It goes on in ${longWaitText(seconds)}.`, 403);
  return new RelayProblem(`starfire is at a limit for the moment. This waits ${inWords(seconds, 'second')}, then it goes on by itself.`, 429, { 'Retry-After': retryAfter });
}

async function refusedAnswer(response) {
  if (response.status === 401 || response.redirected) return new RelayProblem(SIGN_IN);
  let text = '';
  try {
    text = errorText(await response.json());
  } catch (error) {
    text = '';
  }
  text = text || `starfire answered with an error (${response.status}).`;
  if (response.status === 429) return limitReached(text.replace(/\.$/, ''), response.headers.get('retry-after') || '');
  return new RelayProblem(text, response.status === 413 ? 413 : 502);
}

function createCallCollector() {
  const calls = new Map();
  let size = 0;

  function add(pieces) {
    for (const piece of pieces) {
      if (piece === null || typeof piece !== 'object') throw new RelayProblem(BAD_REPLY);
      const index = piece.index ?? calls.size;
      const call = calls.get(index) || { name: '', arguments: '' };
      const { name, arguments: args } = piece.function || {};
      if (typeof name === 'string') call.name += name;
      if (typeof args === 'string') call.arguments += args;
      else if (args !== undefined && args !== null) call.arguments += JSON.stringify(args);
      size += (name || '').length + String(args || '').length;
      if (size > MAX_REPLY_CHARS) throw new RelayProblem(TOO_LONG);
      calls.set(index, call);
    }
  }

  return { add, all: () => [...calls.values()] };
}

function createModelRelay({ guard, approveCommand, approveEdit, isLookOnly, notes, getChoice, complete, onActivity = () => {}, onProblem = () => {}, onToolsLeftOut = () => {}, onAnswer = () => {} }) {
  const key = randomBytes(KEY_BYTES).toString('hex');
  const gate = createToolGate({ guard, approveCommand, approveEdit, isLookOnly, enterFolders: notes && notes.enter });
  const running = new Set();
  let port = 0;

  function isAllowed(request) {
    return request.headers.host === `${LOOPBACK}:${port}` && request.headers.origin === undefined
      && isSameSecret(request.headers.authorization || '', `Bearer ${key}`);
  }

  function sendJson(response, status, value, headers = {}) {
    response.writeHead(status, { 'Content-Type': 'application/json', ...headers });
    response.end(JSON.stringify(value));
  }

  function sendProblem(response, problem) {
    const error = { message: problem.message, type: 'server_error', code: 'starfire_desktop' };
    if (!response.headersSent) sendJson(response, problem.status || 502, { error }, problem.headers);
    else response.end(`data: ${JSON.stringify({ error })}\n\n`);
  }

  function sentBody(asked, choice) {
    const body = { model: `${choice.endpointId}/${choice.model}`, stream: true, messages: gate.restoredMessages(asked.messages.map(restoredMessage)) };
    for (const field of PASSED_FIELDS) {
      if (asked[field] !== undefined) body[field] = asked[field];
    }
    const tools = gate.offeredTools(asked.tools);
    if (tools.length > 0) body.tools = tools;
    else delete body.tool_choice;
    return body;
  }

  function replyCarriedOn(messages) {
    const last = messages.at(-1);
    const call = last && last.role === 'tool' ? gate.callNamed(last.tool_call_id) : null;
    return (call && call.reply) || '';
  }

  async function relayReply(body, response, signal) {
    let answer;
    try {
      answer = await complete(body, signal, replyCarriedOn(body.messages));
    } catch (error) {
      throw new RelayProblem(UNREACHABLE);
    }
    if (!answer.ok || !answer.body || answer.redirected) throw await refusedAnswer(answer);
    if (!(answer.headers.get('content-type') || '').includes('text/event-stream')) throw new RelayProblem(SIGN_IN);
    const level = answer.headers.get(TOOLS_LEFT_OUT_HEADER);
    if (LEVELS_WITHOUT_ALL_TOOLS.has(level)) onToolsLeftOut(level);
    const send = (value) => response.write(`data: ${JSON.stringify(value)}\n\n`);
    const chunk = (delta, finish = null) => ({ id: 'starfire', object: 'chat.completion.chunk', model: RELAY_MODEL, choices: [{ index: 0, delta, finish_reason: finish }] });
    response.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' });
    const collector = createCallCollector();
    const reply = answer.headers.get(REPLY_HEADER) || '';
    let text = '';
    let finish = '';
    let isDone = false;
    for await (const event of eventsIn(answer.body)) {
      onActivity();
      if (event === DONE) {
        isDone = true;
        break;
      }
      const value = parsedEvent(event);
      if (value === null || typeof value !== 'object') throw new RelayProblem(BAD_REPLY);
      if (value.error) throw new RelayProblem(errorText(value) || BAD_REPLY);
      if (value.usage) send({ ...chunk({}), choices: [], usage: value.usage });
      const choice = Array.isArray(value.choices) ? value.choices[0] : null;
      if (!choice) continue;
      const delta = choice.delta || {};
      const shown = {};
      if (typeof delta.content === 'string' && delta.content !== '') {
        shown.content = withoutWrittenCalls(delta.content);
        if (text === '') onAnswer();
        text += delta.content;
        if (text.length > MAX_REPLY_CHARS) throw new RelayProblem(TOO_LONG);
      }
      for (const field of REASONING_FIELDS) {
        if (typeof delta[field] === 'string') shown[field] = withoutWrittenCalls(delta[field]);
      }
      if (Object.keys(shown).length > 0) send(chunk(shown));
      if (Array.isArray(delta.tool_calls)) collector.add(delta.tool_calls);
      if (typeof choice.finish_reason === 'string') finish = choice.finish_reason;
    }
    if (!isDone && finish === '') throw new RelayProblem('The reply broke off, so nothing from its end was done.');
    if (finish === LENGTH) {
      send(chunk({}, LENGTH));
    } else {
      const calls = await gate.gateReply({ text, calls: collector.all() });
      if (signal.aborted) throw new RelayProblem('Stopped.');
      calls.forEach(({ id }) => { gate.callNamed(id).reply = reply; });
      if (calls.length > 0) send(chunk({ tool_calls: calls.map((call, index) => ({ index, ...call })) }));
      send(chunk({}, calls.length > 0 ? 'tool_calls' : 'stop'));
    }
    response.end(`data: ${DONE}\n\n`);
  }

  async function answerCompletion(request, response) {
    const abort = new AbortController();
    running.add(abort);
    response.on('close', () => abort.abort());
    const beat = setInterval(() => {
      if (response.headersSent && !response.writableEnded) response.write(': waiting\n\n');
    }, KEEP_ALIVE_MS);
    try {
      let asked;
      try {
        asked = JSON.parse(await readBody(request));
      } catch (error) {
        throw error instanceof RelayProblem ? error : new RelayProblem('The request was not JSON.', 400);
      }
      if (!asked || !Array.isArray(asked.messages) || asked.stream !== true) throw new RelayProblem('Only streamed chat requests are answered.', 400);
      const choice = getChoice();
      if (!choice) throw new RelayProblem('No question is open.', 409);
      const notesProblem = notes ? notes.problem() : '';
      if (notesProblem) throw new RelayProblem(notesProblem, 409);
      await relayReply(sentBody(asked, choice), response, abort.signal);
    } catch (error) {
      if (!abort.signal.aborted) {
        const problem = error instanceof RelayProblem ? error : new RelayProblem(BAD_REPLY);
        onProblem(problem.message);
        sendProblem(response, problem);
      } else {
        response.destroy();
      }
    } finally {
      clearInterval(beat);
      running.delete(abort);
    }
  }

  function answer(request, response) {
    onActivity();
    if (!isAllowed(request)) {
      sendJson(response, 403, { error: { message: 'Not allowed.' } });
      return;
    }
    if (request.method === 'GET' && request.url === MODELS_PATH) {
      sendJson(response, 200, { object: 'list', data: [{ id: RELAY_MODEL, object: 'model' }] });
      return;
    }
    if (request.method === 'POST' && request.url === COMPLETIONS_PATH) {
      answerCompletion(request, response);
      return;
    }
    sendJson(response, 404, { error: { message: 'Not found.' } });
  }

  const server = http.createServer(answer);

  function start() {
    return new Promise((resolve, reject) => {
      server.once('error', reject);
      server.listen(0, LOOPBACK, () => {
        ({ port } = server.address());
        resolve({ url: `http://${LOOPBACK}:${port}/v1`, key, model: RELAY_MODEL });
      });
    });
  }

  function stopReplies() {
    running.forEach((abort) => abort.abort());
  }

  function close() {
    stopReplies();
    server.close();
    server.closeAllConnections();
  }

  return { start, close, stopReplies, callNamed: gate.callNamed, refuseLater: gate.refuseLater, isBusy: () => running.size > 0 };
}

module.exports = { createModelRelay, SIGN_IN };
