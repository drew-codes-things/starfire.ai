const nodeChildProcess = require('node:child_process');
const nodePath = require('node:path');
const { StringDecoder } = require('node:string_decoder');
const { plainText } = require('./shownText');

const PROTOCOL_VERSION = 1;
const MAX_LINE_CHARS = 8 * 1024 * 1024;
const MAX_STDERR_CHARS = 4000;
const START_TIMEOUT_MS = 30000;
const CONTROL_TIMEOUT_MS = 10000;
const KILL_GRACE_MS = 5000;
const METHOD_NOT_FOUND = -32601;
const CANCELLED = { outcome: { outcome: 'cancelled' } };
const STOPPED = 'ArtyCode was stopped.';
const MAY_BE_OLD = ' It ended before it answered. If it is an older ArtyCode, update it, then open the folder again.';

function saysItKeepsTheMark({ agentCapabilities }) {
  return agentCapabilities?._meta?.arty?.keepsByteOrderMark === true;
}

function createHelperClient({
  command, args, cwd, env, onUpdate, onPermission, onEnd, onActivity = () => {}, spawn = nodeChildProcess.spawn, platform = process.platform,
  startTimeoutMs = START_TIMEOUT_MS, controlTimeoutMs = CONTROL_TIMEOUT_MS, killGraceMs = KILL_GRACE_MS,
}) {
  const waiting = new Map();
  const decoder = new StringDecoder('utf8');
  let child = null;
  let buffer = '';
  let nextId = 1;
  let sessionId = '';
  let earlyUpdates = [];
  let stderrTail = '';
  let endedWith = null;
  let killTimer = null;
  let markEnded = null;
  let hasAnswered = false;
  const ended = new Promise((resolve) => { markEnded = resolve; });

  function end(reason, isCrash) {
    if (endedWith) return;
    endedWith = new Error(reason);
    waiting.forEach(({ reject, timer }) => {
      clearTimeout(timer);
      reject(endedWith);
    });
    waiting.clear();
    onEnd({ reason, isCrash, detail: isCrash ? plainText(stderrTail.replaceAll('\r\n', '\n')).trim() : '' });
  }

  function write(message) {
    if (child && child.stdin.writable) child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', ...message })}\n`);
  }

  function request(method, params, timeoutMs = 0) {
    if (endedWith) return Promise.reject(endedWith);
    const id = nextId;
    nextId += 1;
    return new Promise((resolve, reject) => {
      const timer = timeoutMs ? setTimeout(() => fail(`ArtyCode did not answer in time (${method}), so it was stopped.`), timeoutMs) : null;
      waiting.set(id, { resolve, reject, timer });
      write({ id, method, params });
    });
  }

  function fail(reason) {
    end(reason, true);
    stop();
  }

  async function answerPermission(message) {
    const { id, params } = message;
    let result = CANCELLED;
    try {
      const isOurs = params && sessionId !== '' && params.sessionId === sessionId;
      const optionId = isOurs ? await onPermission(params) : null;
      if (typeof optionId === 'string') result = { outcome: { outcome: 'selected', optionId } };
    } catch (error) {
      console.error(`A question from ArtyCode was answered with no: ${error.message}`);
    }
    write({ id, result });
  }

  function takeUpdate(params) {
    if (!params || typeof params !== 'object' || !params.update) return;
    if (sessionId === '') earlyUpdates.push(params);
    else if (params.sessionId === sessionId) onUpdate(params.update);
  }

  function settle(message) {
    const asked = waiting.get(message.id);
    if (!asked) return;
    waiting.delete(message.id);
    hasAnswered = true;
    clearTimeout(asked.timer);
    if (message.error) asked.reject(new Error(plainText(message.error.message || 'ArtyCode refused the request.').slice(0, 1000)));
    else asked.resolve(message.result);
  }

  function take(line) {
    let message;
    try {
      message = JSON.parse(line);
    } catch (error) {
      fail('ArtyCode sent something that is not its protocol, so it was stopped.');
      return;
    }
    if (message === null || typeof message !== 'object') return;
    onActivity();
    if (typeof message.method !== 'string') settle(message);
    else if (message.method === 'session/update') takeUpdate(message.params);
    else if (message.id === undefined) return;
    else if (message.method === 'session/request_permission') answerPermission(message);
    else write({ id: message.id, error: { code: METHOD_NOT_FOUND, message: 'starfire Desktop does not offer this.' } });
  }

  function takeOutput(chunk) {
    if (endedWith) return;
    const lines = (buffer + decoder.write(chunk)).split('\n');
    buffer = lines.pop();
    if (buffer.length > MAX_LINE_CHARS) {
      fail('ArtyCode sent a message that is too large, so it was stopped.');
      return;
    }
    lines.filter((line) => line.trim() !== '').forEach(take);
  }

  function launch() {
    child = spawn(command, args, { cwd, env, shell: false, windowsHide: true, detached: platform !== 'win32', stdio: ['pipe', 'pipe', 'pipe'] });
    child.stdin.on('error', () => {});
    child.stdout.on('data', takeOutput);
    child.stderr.on('data', (chunk) => { stderrTail = (stderrTail + chunk.toString('utf8')).slice(-MAX_STDERR_CHARS); });
    child.on('error', (error) => {
      end(`ArtyCode could not be started: ${error.message}`, true);
      markEnded();
    });
    child.on('close', (code, signal) => {
      clearTimeout(killTimer);
      end(`ArtyCode ended by itself (${signal || `code ${code}`}).${hasAnswered ? '' : MAY_BE_OLD}`, true);
      markEnded();
    });
  }

  async function start(folder) {
    launch();
    const greeting = await request('initialize', { protocolVersion: PROTOCOL_VERSION, clientCapabilities: {} }, startTimeoutMs);
    if (!greeting || greeting.protocolVersion !== PROTOCOL_VERSION) throw new Error('This ArtyCode speaks another version of the protocol. Update ArtyCode and starfire Desktop.');
    const opened = await request('session/new', { cwd: folder, mcpServers: [] }, startTimeoutMs);
    if (!opened || typeof opened.sessionId !== 'string' || opened.sessionId === '') throw new Error('ArtyCode did not open the folder.');
    sessionId = opened.sessionId;
    earlyUpdates.filter((params) => params.sessionId === sessionId).forEach((params) => onUpdate(params.update));
    earlyUpdates = [];
    return { keepsMark: saysItKeepsTheMark(greeting) };
  }

  function hasPrinted(text, timeoutMs) {
    if (stderrTail.includes(text)) return Promise.resolve(true);
    return new Promise((resolve) => {
      const settleWith = (isFound) => {
        clearTimeout(timer);
        child.stderr.off('data', look);
        resolve(isFound);
      };
      const look = () => { if (stderrTail.includes(text)) settleWith(true); };
      const timer = setTimeout(() => settleWith(false), timeoutMs);
      child.stderr.on('data', look);
    });
  }

  function signalGroup(signal) {
    if (!child || child.exitCode !== null || child.signalCode !== null || !child.pid) return;
    try {
      if (platform === 'win32') child.kill(signal);
      else process.kill(-child.pid, signal);
    } catch (error) {
      if (error.code !== 'ESRCH') console.error(`ArtyCode could not be stopped with ${signal}: ${error.message}`);
    }
  }

  function endTree() {
    if (child.exitCode !== null || child.signalCode !== null) return;
    const taskkill = nodePath.win32.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'taskkill.exe');
    const killer = nodeChildProcess.spawn(taskkill, ['/f', '/t', '/pid', String(child.pid)], { shell: false, windowsHide: true, stdio: 'ignore' });
    killer.on('error', (error) => console.error(`ArtyCode's processes could not be ended: ${error.message}`));
    killer.on('close', () => child.stdin.end());
  }

  function stop() {
    end(STOPPED, false);
    if (child && child.pid && killTimer === null) {
      if (platform === 'win32') {
        endTree();
      } else {
        child.stdin.end();
        child.kill('SIGTERM');
      }
      killTimer = setTimeout(() => signalGroup('SIGKILL'), killGraceMs);
    }
    return child && child.pid ? ended : Promise.resolve();
  }

  return {
    start,
    stop,
    hasPrinted,
    setMode: (modeId) => request('session/set_mode', { sessionId, modeId }, controlTimeoutMs),
    prompt: async (text) => {
      const result = await request('session/prompt', { sessionId, prompt: [{ type: 'text', text }] });
      if (!result || typeof result.stopReason !== 'string') throw new Error('ArtyCode ended the question without an answer.');
      return result.stopReason;
    },
    cancel: () => write({ method: 'session/cancel', params: { sessionId } }),
    fail,
  };
}

module.exports = { createHelperClient };
