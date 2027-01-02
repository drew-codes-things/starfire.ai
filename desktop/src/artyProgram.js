const crypto = require('node:crypto');
const nodeChildProcess = require('node:child_process');
const path = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const { text } = require('node:stream/consumers');
const { messageFrom, MAX_LINE_CHARS } = require('./artyMessages');
const { endTree } = require('./endTree');
const { LET_GO_MS } = require('./letGo');
const { endMarked, isMarkedAlive } = require('./processMark');
const { closeRunGroup, endRunGroup, isRunGroupLeft, openRunGroup } = require('./runGroup');
const { MOST_UNREAD_BYTES, NOT_READ_CODE } = require('./unreadLimit');

const KEEPER = path.join(__dirname, 'partsKeeper.js');
const MARK_PIPE = 3;
const APP_PIPE = 4;
const NO_SHELL = 126;
const PROOF_TEXT = 'starfire-arty-parts:ready';
const PROTOCOL_VERSION = 2;
const SECRET_BYTES = 32;
const MAX_ERROR_CHARS = 2000;
const RESTART_DELAYS_MS = [1000, 2000, 5000, 10000, 30000];
const TIMINGS = { watchMs: 5000, startupMs: 60000, stuckMs: 45000, graceMs: 3000, steadyMs: 60000, lookAgainMs: 100, restartDelaysMs: RESTART_DELAYS_MS };
const PASSED_ON = new Set([
  'PATH', 'HOME', 'USER', 'LOGNAME', 'LANG', 'LANGUAGE', 'LC_ALL', 'LC_CTYPE', 'TZ', 'TMPDIR', 'TMP', 'TEMP',
  'DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'XDG_RUNTIME_DIR', 'XDG_SESSION_ID', 'XDG_SESSION_TYPE', 'XDG_CURRENT_DESKTOP', 'DBUS_SESSION_BUS_ADDRESS',
  'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'COMSPEC', 'PATHEXT', 'USERNAME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'PROGRAMDATA',
]);
const KEEPS_TO_ITS_FILES = { PYTHONDONTWRITEBYTECODE: '1', PYTHONNOUSERSITE: '1' };
const KEEPS_STOPPING = 'Arty keeps stopping, so starfire no longer starts it. Press Try again, or remove the voice parts and fetch them again.';
const NEVER_READY = 'Arty keeps stopping before it is ready, so it may be made for another version of starfire Desktop. Remove the voice parts and fetch them again.';
const OTHER_VERSION = 'This program of Arty is made for another version of starfire Desktop, so it was ended. Remove the voice parts and fetch them again.';
const TOO_SLOW = 'Arty took too long to get ready, so it was ended. Press Try again.';
const NOT_TAKEN = 'Arty sent something that starfire Desktop could not take, so it was ended.';
const NOT_READ = 'Arty does not read what starfire Desktop answers, so it was ended.';
const UNGUARDED = 'Arty was not started: the system program /bin/sh could not be started, and starfire needs it to end Arty for certain.';
const NOT_PROVEN = 'The program did not prove that starfire started it, so it was ended.';

function otherRuns(port) {
  return `Something on this computer answers as Arty Desktop on port ${port}, so starfire does not start Arty a second time. Quit Arty Desktop to use Arty here. If Arty Desktop is not running, another program uses that port.`;
}

function proofFor(secret) {
  return crypto.createHmac('sha256', secret).update(PROOF_TEXT).digest('hex');
}

function isProof(value, secret) {
  const expected = Buffer.from(proofFor(secret));
  const given = Buffer.from(typeof value === 'string' ? value : '');
  return given.length === expected.length && crypto.timingSafeEqual(given, expected);
}

function programEnvironment(env) {
  return { ...Object.fromEntries(Object.entries(env).filter(([name]) => PASSED_ON.has(name.toUpperCase()))), ...KEEPS_TO_ITS_FILES };
}

function createArtyProgram({
  getCommand, isOldArtyRunning, getOldArtyPort, onState = () => {}, onMessage = () => {}, onReady = () => {}, onGone = () => {}, timings = {}, env = process.env,
  execPath = process.execPath, platform = process.platform, spawn = nodeChildProcess.spawn, now = Date.now, openGroup = openRunGroup,
}) {
  const times = { ...TIMINGS, ...timings };
  const isWindows = platform === 'win32';
  let state = { state: 'off', message: '' };
  let isWanted = false;
  let isChecking = false;
  let stopper = new AbortController();
  let watchTimer = null;
  let failures = 0;
  let wasReady = false;
  let notBefore = 0;
  let running = null;

  function setState(name, message = '') {
    if (state.state === name && state.message === message) return;
    state = { state: name, message };
    onState(state);
  }

  function write(own, message) {
    if (own.isEnding || own.process.stdin.destroyed) return false;
    if (message.key) own.secrets.push(message.key);
    const line = Buffer.from(`${JSON.stringify(message)}\n`);
    if (own.process.stdin.writableLength + line.length > MOST_UNREAD_BYTES) {
      giveUp(NOT_READ);
      return false;
    }
    own.process.stdin.write(line);
    return true;
  }

  function withoutSecrets(own, printed) {
    return own.secrets.reduce((kept, secret) => kept.replaceAll(secret, '[secret]'), printed);
  }

  function reportNotEnded(error) {
    if (error.code !== 'ESRCH') console.error(`Arty could not be ended: ${error.message}`);
  }

  function endProcessGroup(own) {
    try {
      process.kill(-own.process.pid, 'SIGKILL');
    } catch (error) {
      reportNotEnded(error);
    }
  }

  function forceEnd(own) {
    if (own.isKeeperGone) return;
    if (isWindows) {
      endTree(own.process.pid, reportNotEnded);
      return;
    }
    if (own.runGroup) endRunGroup(own.runGroup);
    endProcessGroup(own);
  }

  function endRunning() {
    const own = running;
    if (!own) return Promise.resolve();
    if (!own.isEnding) {
      own.isEnding = true;
      own.process.stdin.end();
      own.forceTimer = setTimeout(() => forceEnd(own), times.graceMs * 2);
    }
    return own.ended;
  }

  function endAtOnce() {
    const own = running;
    if (!own) return;
    endRunning();
    setTimeout(() => forceEnd(own), LET_GO_MS);
  }

  function giveUp(message) {
    isWanted = false;
    stopper.abort();
    clearInterval(watchTimer);
    const ended = endRunning();
    setState('problem', message);
    return ended;
  }

  function planRestart(own) {
    if (own.errors) console.error(`Arty stopped. The last thing it printed: ${own.errors}`);
    if (own.readyAt !== null && now() - own.readyAt > times.steadyMs) failures = 0;
    if (failures >= times.restartDelaysMs.length) {
      giveUp(wasReady ? KEEPS_STOPPING : NEVER_READY);
      return;
    }
    notBefore = now() + times.restartDelaysMs[failures];
    failures += 1;
    setState('starting');
  }

  function isGroupLeft(own) {
    if (isWindows || own.hasGroupEnded) return false;
    try {
      process.kill(-own.process.pid, 0);
      return true;
    } catch (error) {
      own.hasGroupEnded = error.code === 'ESRCH';
      return !own.hasGroupEnded;
    }
  }

  async function isProgramLeft(own, until) {
    if (!own.mark) return false;
    try {
      await endMarked(own.mark);
      return await isMarkedAlive(own.mark);
    } catch (error) {
      if (now() < until) return true;
      console.error(`Whether Arty has ended is not known, so only its own group is ended: ${error.message}`);
      return false;
    }
  }

  async function giveTimeToLetGo(own) {
    const until = now() + LET_GO_MS;
    while (own.mark && now() < until && await isMarkedAlive(own.mark).catch(() => false)) await delay(times.lookAgainMs);
  }

  async function lookAfterProgram(own) {
    await giveTimeToLetGo(own);
    if (own.runGroup) endRunGroup(own.runGroup);
    const until = now() + times.graceMs;
    for (;;) {
      const isAnyLeft = isGroupLeft(own) || (own.runGroup !== null && isRunGroupLeft(own.runGroup));
      if (!(await isProgramLeft(own, until)) && (!isAnyLeft || now() >= until)) break;
      await delay(times.lookAgainMs);
    }
    if (isGroupLeft(own)) endProcessGroup(own);
  }

  async function handleKeeperGone(own) {
    own.isKeeperGone = true;
    own.isEnding = true;
    clearTimeout(own.forceTimer);
    await own.markRead;
    await lookAfterProgram(own);
    handleGone(own);
  }

  function handleGone(own) {
    running = null;
    if (own.runGroup) closeRunGroup(own.runGroup);
    onGone();
    if (isWanted && own.isUnguarded) giveUp(UNGUARDED);
    else if (isWanted && !own.isMakingRoom) planRestart(own);
    own.resolveEnded();
  }

  function handleLine(own, line) {
    if (own.isEnding) return;
    const message = messageFrom(line);
    if (own.readyAt === null) {
      if (message?.type !== 'ready' || !isProof(message.proof, own.secret)) {
        giveUp(NOT_PROVEN);
        return;
      }
      if (message.version !== PROTOCOL_VERSION) {
        giveUp(OTHER_VERSION);
        return;
      }
      wasReady = true;
      own.readyAt = now();
      own.answeredAt = now();
      setState('on');
      onReady();
      return;
    }
    if (!message) return;
    if (message.type === 'pong') own.answeredAt = now();
    else onMessage(message);
  }

  function readLines(own, chunk) {
    own.unread += chunk;
    const lines = own.unread.split('\n');
    own.unread = lines.pop();
    lines.forEach((line) => handleLine(own, line));
    if (own.unread.length > MAX_LINE_CHARS) endRunning();
  }

  function takeOutput(own, chunk) {
    try {
      readLines(own, chunk);
    } catch (error) {
      console.error(`A message of Arty could not be taken: ${withoutSecrets(own, error.message)}`);
      giveUp(NOT_TAKEN);
    }
  }

  async function launch(signal) {
    const { program, args, cwd } = await getCommand(signal);
    if (!isWanted) return;
    const runGroup = openGroup();
    const child = spawn(execPath, [KEEPER, String(times.graceMs), runGroup || '', program, ...args], {
      cwd, env: { ...programEnvironment(env), ELECTRON_RUN_AS_NODE: '1' }, shell: false, windowsHide: true, detached: !isWindows, stdio: ['pipe', 'pipe', 'pipe', 'pipe', 'pipe'],
    });
    const secret = crypto.randomBytes(SECRET_BYTES).toString('hex');
    const own = { process: child, runGroup, secret, secrets: [secret], startedAt: now(), readyAt: null, answeredAt: 0, unread: '', errors: '', isEnding: false };
    own.ended = new Promise((resolve) => { own.resolveEnded = resolve; });
    running = own;
    own.markRead = text(child.stdio[MARK_PIPE]).then((mark) => { own.mark = mark ? JSON.parse(mark) : null; }).catch((error) => { own.errors = error.message; });
    child.on('error', (error) => {
      own.errors = error.message;
      if (child.pid === undefined) handleGone(own);
    });
    child.on('exit', (code) => {
      if (code === NOT_READ_CODE) giveUp(NOT_READ);
      own.isUnguarded = !isWindows && code === NO_SHELL;
      handleKeeperGone(own);
    });
    child.stdin.on('error', () => {});
    child.stdio[APP_PIPE].on('error', () => {});
    child.stdout.setEncoding('utf8').on('data', (chunk) => takeOutput(own, chunk));
    child.stderr.setEncoding('utf8').on('data', (chunk) => { own.errors = withoutSecrets(own, `${own.errors}${chunk}`).slice(-MAX_ERROR_CHARS); });
    setState('starting');
    write(own, { type: 'hello', version: PROTOCOL_VERSION, secret: own.secret });
  }

  async function makeRoomForOldArty() {
    if (running) {
      running.isMakingRoom = true;
      await endRunning();
    }
    if (isWanted) setState('other', otherRuns(getOldArtyPort()));
  }

  function isStuck(own) {
    return own.readyAt === null ? now() - own.startedAt > times.startupMs : now() - own.answeredAt > times.stuckMs;
  }

  async function check(signal) {
    const isOther = await isOldArtyRunning();
    if (!isWanted) return;
    if (isOther) {
      await makeRoomForOldArty();
      return;
    }
    if (!running) {
      if (now() >= notBefore) await launch(signal);
      return;
    }
    if (isStuck(running)) await endRunning();
    else if (running.readyAt !== null) write(running, { type: 'ping' });
  }

  async function watch() {
    if (isChecking) return;
    isChecking = true;
    const { signal } = stopper;
    try {
      await check(signal);
    } catch (error) {
      if (!signal.aborted) await giveUp(`Arty could not be started: ${error.message}`);
    } finally {
      isChecking = false;
    }
    if (signal.aborted && isWanted) await watch();
  }

  function start() {
    if (isWanted) return Promise.resolve();
    isWanted = true;
    stopper = new AbortController();
    failures = 0;
    wasReady = false;
    notBefore = 0;
    setState('starting');
    watchTimer = setInterval(watch, times.watchMs);
    return watch();
  }

  async function stop() {
    isWanted = false;
    stopper.abort();
    clearInterval(watchTimer);
    await endRunning();
    if (!isWanted) setState('off');
  }

  return {
    start,
    stop,
    endAtOnce,
    refuse: giveUp,
    endSlowSetup: () => giveUp(TOO_SLOW),
    state: () => state,
    isRunning: () => running !== null,
    send: (message) => state.state === 'on' && running !== null && write(running, message),
  };
}

module.exports = { createArtyProgram, proofFor, otherRuns };
