const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { createArtyProgram, otherRuns } = require('../src/artyProgram');
const { createOldArtyCheck } = require('../src/oldArty');
const { LET_GO_MS } = require('../src/letGo');
const { closeRunGroup, openRunGroup } = require('../src/runGroup');
const { isAlive, linesOf, messagesIn, pidsIn, scratchFolder, STAND_IN, until } = require('./fixtures/artyRig');

const QUICK = { watchMs: 30, graceMs: 150, startupMs: 5000, stuckMs: 5000, restartDelaysMs: [10, 10] };

function endLeftOvers(logFile) {
  pidsIn(logFile).filter(isAlive).forEach((pid) => process.kill(pid, 'SIGKILL'));
}

function build(t, habits = [], { timings = {}, wrapCommand = (command) => command, ...options } = {}) {
  let program = null;
  let logFile = '';
  t.after(() => endLeftOvers(logFile));
  t.after(() => program.stop());
  const folder = scratchFolder(t);
  logFile = path.join(folder, 'log');
  const states = [];
  let gone = 0;
  program = createArtyProgram({
    getCommand: () => wrapCommand({ program: process.execPath, args: [STAND_IN, logFile, ...habits], cwd: folder }),
    isOldArtyRunning: async () => false, onState: ({ state }) => states.push(state), onGone: () => { gone += 1; }, timings: { ...QUICK, ...timings }, ...options,
  });
  return { program, logFile, states, timesGone: () => gone };
}

const isOn = (program) => () => program.state().state === 'on';

test('the program starts with a new secret each time, proves it, and nothing of Electron or Python leaks into it', async (t) => {
  const env = { ...process.env, ELECTRON_RUN_AS_NODE: '1', PYTHONHOME: '/x', PYTHONPATH: '/y' };
  const { program, logFile, states } = build(t, [], { env });
  await program.start();
  await until(isOn(program), 'it is ready');
  assert.deepEqual(states, ['starting', 'on']);
  assert.deepEqual(messagesIn(logFile)[0], { type: 'hello', secretLength: 64 });
  assert.ok(linesOf(logFile).includes('environment '));
  const [pid] = pidsIn(logFile);
  await program.stop();
  assert.equal(program.state().state, 'off');
  assert.equal(isAlive(pid), false);
});

test('of the environment only a short list of names reaches the program', async (t) => {
  const env = { ...process.env, OPENAI_API_KEY: 'x', AWS_SECRET_ACCESS_KEY: 'x', GITHUB_TOKEN: 'x', SSH_AUTH_SOCK: '/x', LD_PRELOAD: '', MADE_UP: 'x', LANG: 'C.UTF-8', DISPLAY: ':99', XDG_SESSION_ID: '7' };
  const { program, logFile } = build(t, ['names-environment'], { env });
  await program.start();
  await until(isOn(program), 'it is ready');
  const names = linesOf(logFile).find((line) => line.startsWith('names ')).slice(6).split(',');
  for (const name of ['OPENAI_API_KEY', 'AWS_SECRET_ACCESS_KEY', 'GITHUB_TOKEN', 'SSH_AUTH_SOCK', 'LD_PRELOAD', 'MADE_UP']) assert.equal(names.includes(name), false, name);
  for (const name of ['PATH', 'LANG', 'DISPLAY', 'XDG_SESSION_ID', 'PYTHONDONTWRITEBYTECODE', 'PYTHONNOUSERSITE']) assert.equal(names.includes(name), true, name);
});

test('starting twice runs one program', async (t) => {
  const { program, logFile } = build(t);
  await Promise.all([program.start(), program.start()]);
  await until(isOn(program), 'it is ready');
  await until(() => messagesIn(logFile).filter(({ type }) => type === 'ping').length > 2, 'it was asked a few times');
  assert.equal(pidsIn(logFile).length, 1);
});

test('a program that cannot prove the secret is ended and not started again', async (t) => {
  const { program, logFile } = build(t, ['wrong-proof']);
  await program.start();
  await until(() => program.state().state === 'problem' && !program.isRunning(), 'it is refused');
  assert.match(program.state().message, /did not prove/);
  assert.equal(program.send({ type: 'allow' }), false);
  await new Promise((resolve) => setTimeout(resolve, 100));
  assert.equal(pidsIn(logFile).length, 1);
});

test('the program is greeted with version 2', async (t) => {
  const { program, logFile } = build(t);
  await program.start();
  await until(isOn(program), 'it is ready');
  assert.ok(linesOf(logFile).includes('version 2'));
});

for (const [what, habit] of [['says it is version 1', 'says-version-1'], ['leaves when it hears of version 2', 'leaves-version-2']]) {
  test(`a program that ${what} is refused with a plain sentence`, async (t) => {
    t.mock.method(console, 'error', () => {});
    let timesReady = 0;
    const { program } = build(t, [habit], { onReady: () => { timesReady += 1; } });
    await program.start();
    await until(() => program.state().state === 'problem' && !program.isRunning(), 'it is refused');
    assert.match(program.state().message, /made for another version of starfire Desktop.*fetch them again\.$/);
    assert.equal(timesReady, 0);
  });
}

test('a program that keeps stopping is started again a few times, then left alone', async (t) => {
  t.mock.method(console, 'error', () => {});
  const { program, logFile, timesGone } = build(t, ['crashes']);
  await program.start();
  await until(() => program.state().state === 'problem', 'it gives up');
  assert.match(program.state().message, /keeps stopping/);
  assert.equal(pidsIn(logFile).length, 3);
  assert.equal(timesGone(), 3);
});

test('a program that stops answering is ended and started again', async (t) => {
  const { program, logFile } = build(t, ['silent', 'stubborn'], { timings: { stuckMs: 150 } });
  await program.start();
  await until(() => pidsIn(logFile).length >= 4, 'a second one runs');
  const [first, helper] = pidsIn(logFile);
  assert.deepEqual([isAlive(first), isAlive(helper)], [false, false]);
});

test('stopping ends a program that does not listen, and what it started', { skip: process.platform === 'win32' }, async (t) => {
  const { program, logFile } = build(t, ['stubborn']);
  await program.start();
  await until(isOn(program), 'it is ready');
  const pids = await until(() => pidsIn(logFile).length === 2 && pidsIn(logFile), 'both run');
  assert.deepEqual(pids.map(isAlive), [true, true]);
  await program.stop();
  await until(() => !pids.some(isAlive), 'both are gone');
});

function keeperIn(logFile) {
  return Number(linesOf(logFile).find((line) => line.startsWith('keeper ')).slice(7));
}

async function killKeeperOf({ program, logFile, onGoneNow }) {
  await program.start();
  await until(isOn(program), 'it is ready');
  const first = await until(() => pidsIn(logFile).length === 2 && pidsIn(logFile), 'both run');
  onGoneNow.look = () => first.map(isAlive);
  process.kill(keeperIn(logFile), 'SIGKILL');
  return first;
}

test('a killed keeper takes the program with it before it counts as gone and before a second one starts', { skip: process.platform === 'win32' }, async (t) => {
  t.mock.method(console, 'error', () => {});
  const onGoneNow = {};
  const seen = [];
  const { program, logFile } = build(t, ['stubborn'], { onGone: () => seen.push(onGoneNow.look()) });
  await killKeeperOf({ program, logFile, onGoneNow });
  await until(() => pidsIn(logFile).length === 4, 'a second one runs');
  assert.deepEqual(seen[0], [false, false]);
});

test('a program that left the group of its keeper is still found, ended and waited for', { skip: process.platform !== 'linux' }, async (t) => {
  t.mock.method(console, 'error', () => {});
  const onGoneNow = {};
  const seen = [];
  const { program, logFile } = build(t, ['stubborn'], {
    openGroup: () => null, onGone: () => seen.push(onGoneNow.look()[0]), wrapCommand: (command) => ({ ...command, program: 'setsid', args: [command.program, ...command.args] }),
  });
  const [pid] = await killKeeperOf({ program, logFile, onGoneNow });
  await program.stop();
  assert.equal(isAlive(pid), false);
  assert.deepEqual(seen, [false]);
});

test('a keeper killed together with starfire Desktop leaves no program behind', { skip: process.platform === 'win32' }, async (t) => {
  let logFile = '';
  t.after(() => endLeftOvers(logFile));
  const folder = scratchFolder(t);
  logFile = path.join(folder, 'log');
  const app = spawn(process.execPath, [path.join(__dirname, 'fixtures', 'crashingApp.js'), logFile, folder], { stdio: 'ignore' });
  const pids = await until(() => pidsIn(logFile).length === 2 && pidsIn(logFile), 'both run');
  app.kill('SIGKILL');
  process.kill(keeperIn(logFile), 'SIGKILL');
  await until(() => !pids.some(isAlive), 'both are gone');
});

test('a crash of starfire Desktop leaves no program behind', { skip: process.platform === 'win32' }, async (t) => {
  const folder = scratchFolder(t);
  const logFile = path.join(folder, 'log');
  const app = spawn(process.execPath, [path.join(__dirname, 'fixtures', 'crashingApp.js'), logFile, folder], { stdio: 'ignore' });
  const pids = await until(() => pidsIn(logFile).length === 2 && pidsIn(logFile), 'both run');
  t.after(() => pids.filter(isAlive).forEach((pid) => process.kill(pid, 'SIGKILL')));
  app.kill('SIGKILL');
  await until(() => !pids.some(isAlive), 'both are gone');
});

const LONG_GRACE_MS = 5000;
const GONE_WITHIN_MS = 1000;
const SETTLED_MS = 300;
const LOOKS_BEFORE_THE_CRASH = 3;

function withPreload(...names) {
  const preloads = names.flatMap((name) => ['--require', path.join(__dirname, 'fixtures', name)]);
  return (file, args, options) => spawn(file, [...preloads, ...args], options);
}

function waitsIn(folder, timer) {
  return linesOf(path.join(folder, 'timers')).filter((line) => line.startsWith(`${timer} `)).map((line) => Number(line.split(' ').at(-1)));
}

function assertEndedInTime(folder) {
  const planned = Math.max(0, ...waitsIn(folder, 'setInterval look')) + Math.min(...waitsIn(folder, 'setTimeout endGroup'));
  assert.ok(planned < GONE_WITHIN_MS, `the keeper waits up to ${planned} ms`);
  assert.deepEqual(waitsIn(folder, 'fired setTimeout endGroup'), [LET_GO_MS]);
}

async function startCrashingApp(t, habit = 'stubborn', way = '') {
  let logFile = '';
  t.after(() => endLeftOvers(logFile));
  const folder = scratchFolder(t);
  logFile = path.join(folder, 'log');
  const app = spawn(process.execPath, [path.join(__dirname, 'fixtures', 'crashingApp.js'), logFile, folder, String(LONG_GRACE_MS), habit, way], { stdio: 'ignore' });
  t.after(() => app.kill('SIGKILL'));
  const pids = await until(() => pidsIn(logFile).length === 2 && messagesIn(logFile).length > 0 && pidsIn(logFile), 'both run');
  await new Promise((resolve) => setTimeout(resolve, SETTLED_MS));
  return { app, logFile, pids };
}

test('a crash of starfire Desktop ends a program that does not listen within a second', { skip: process.platform === 'win32' }, async (t) => {
  const { app, logFile, pids } = await startCrashingApp(t);
  app.kill('SIGKILL');
  await until(() => !pids.some(isAlive), 'both are gone');
  assertEndedInTime(path.dirname(logFile));
});

async function startWithHeldKey(t) {
  const started = await startCrashingApp(t, 'holds-key');
  const letsGo = () => until(() => linesOf(started.logFile).includes('key let go'), 'the key is let go');
  return { ...started, letsGo };
}

test('when starfire Desktop is killed the program still gets to let go of a key', { skip: process.platform === 'win32' }, async (t) => {
  const { app, pids, letsGo } = await startWithHeldKey(t);
  app.kill('SIGKILL');
  await until(() => !pids.some(isAlive), 'both are gone');
  await letsGo();
});

test('when the keeper is killed too the program still gets to let go of a key', { skip: process.platform === 'win32' }, async (t) => {
  const { app, logFile, pids, letsGo } = await startWithHeldKey(t);
  app.kill('SIGKILL');
  process.kill(keeperIn(logFile), 'SIGKILL');
  await until(() => !pids.some(isAlive), 'both are gone');
  await letsGo();
});

for (const [what, end] of Object.entries({
  'only the keeper is killed': ({ logFile }) => process.kill(keeperIn(logFile), 'SIGKILL'),
  'it is ended at once': ({ program }) => program.endAtOnce(),
})) {
  test(`when ${what} the program still gets to let go of a key`, { skip: process.platform === 'win32' }, async (t) => {
    t.mock.method(console, 'error', () => {});
    const { program, logFile } = build(t, ['holds-key'], { timings: { graceMs: LONG_GRACE_MS, restartDelaysMs: [LONG_GRACE_MS] } });
    await program.start();
    await until(isOn(program), 'it is ready');
    const pids = await until(() => pidsIn(logFile).length === 2 && pidsIn(logFile), 'both run');
    end({ program, logFile });
    await until(() => !pids.some(isAlive), 'both are gone');
    assert.ok(linesOf(logFile).includes('key let go'));
  });
}

test('when the program alone dies, what it started still gets to let go of a key', { skip: process.platform === 'win32' }, async (t) => {
  t.mock.method(console, 'error', () => {});
  const { program, logFile, timesGone } = build(t, ['dies-in-a-press'], { timings: { restartDelaysMs: [LONG_GRACE_MS] } });
  await program.start();
  await until(() => timesGone() === 1, 'it is gone');
  assert.ok(linesOf(logFile).includes('key let go'));
});

test('a closed pipe to starfire Desktop alone ends the program within a second', { skip: process.platform === 'win32' }, async (t) => {
  t.mock.method(console, 'error', () => {});
  let keeper = null;
  const { program, logFile } = build(t, ['stubborn'], {
    spawn: (...command) => { keeper = withPreload('keeperTimers.js')(...command); return keeper; }, timings: { graceMs: LONG_GRACE_MS, restartDelaysMs: [LONG_GRACE_MS] },
  });
  await program.start();
  await until(isOn(program), 'it is ready');
  const pids = await until(() => pidsIn(logFile).length === 2 && pidsIn(logFile), 'both run');
  keeper.stdio[4].destroy();
  await until(() => !pids.some(isAlive), 'both are gone');
  assertEndedInTime(path.dirname(logFile));
});

test('while the system still writes down a crash of starfire Desktop the program is ended already', { skip: process.platform !== 'linux' }, async (t) => {
  t.mock.method(console, 'error', () => {});
  const { program, logFile } = build(t, ['stubborn'], { spawn: withPreload('dumpingApp.js', 'keeperTimers.js'), timings: { graceMs: LONG_GRACE_MS, restartDelaysMs: [LONG_GRACE_MS] } });
  await program.start();
  await until(isOn(program), 'it is ready');
  const pids = await until(() => pidsIn(logFile).length === 2 && pidsIn(logFile), 'both run');
  await until(() => waitsIn(path.dirname(logFile), 'fired setInterval look').length >= LOOKS_BEFORE_THE_CRASH, 'the keeper looked a few times');
  assert.deepEqual(pids.map(isAlive), [true, true]);
  fs.writeFileSync(path.join(path.dirname(logFile), 'dumping'), '');
  await until(() => !pids.some(isAlive), 'both are gone');
  assertEndedInTime(path.dirname(logFile));
});

test('without the shell that ends everything with the keeper nothing is started, and it says why', { skip: process.platform === 'win32' }, async (t) => {
  t.mock.method(console, 'error', () => {});
  const { program, logFile, states } = build(t, ['stubborn'], { spawn: withPreload('otherShell.js') });
  await program.start();
  await until(() => program.state().state === 'problem' && !program.isRunning(), 'it gives up');
  await new Promise((resolve) => setTimeout(resolve, 300));
  assert.deepEqual(pidsIn(logFile), []);
  assert.match(program.state().message, /\/bin\/sh/);
  assert.deepEqual(states, ['starting', 'problem']);
});

test('a program whose shell is ended is ended too', { skip: process.platform === 'win32' }, async (t) => {
  t.mock.method(console, 'error', () => {});
  const { program, logFile } = build(t, ['stubborn'], { spawn: withPreload('otherShell.js'), timings: { restartDelaysMs: [LONG_GRACE_MS] } });
  const shell = path.join(path.dirname(logFile), 'shell');
  fs.writeFileSync(shell, `#!/bin/sh\necho $$ > "${shell}.pid"\nexec sleep 60\n`, { mode: 0o755 });
  await program.start();
  await until(isOn(program), 'it is ready');
  const pids = await until(() => pidsIn(logFile).length === 2 && pidsIn(logFile), 'both run');
  process.kill(Number(fs.readFileSync(`${shell}.pid`, 'utf8')), 'SIGKILL');
  await until(() => !pids.some(isAlive), 'both are gone');
});

function hasRunGroups() {
  const folder = openRunGroup();
  if (folder) closeRunGroup(folder);
  return folder !== null;
}

const scatterSkip = { skip: !hasRunGroups() && 'this system gives no cgroup of its own' };

test('a helper that left the group of the program goes with a crash of starfire Desktop, also when the keeper is killed too', scatterSkip, async (t) => {
  for (const isKeeperKilled of [false, true]) {
    const { app, logFile, pids } = await startCrashingApp(t, 'scatters');
    app.kill('SIGKILL');
    if (isKeeperKilled) process.kill(keeperIn(logFile), 'SIGKILL');
    await until(() => !pids.some(isAlive), 'both are gone');
  }
});

test('a helper that left the group of the program goes with a stop and with a killed keeper, and leaves no cgroup', scatterSkip, async (t) => {
  t.mock.method(console, 'error', () => {});
  const opened = [];
  const openGroup = () => { opened.push(openRunGroup()); return opened.at(-1); };
  const { program, logFile } = build(t, ['scatters'], { openGroup });
  await program.start();
  await until(isOn(program), 'it is ready');
  const first = await until(() => pidsIn(logFile).length === 2 && pidsIn(logFile), 'both run');
  process.kill(keeperIn(logFile), 'SIGKILL');
  const second = await until(() => pidsIn(logFile).length === 4 && pidsIn(logFile).slice(2), 'a second one runs');
  assert.deepEqual(first.map(isAlive), [false, false]);
  await until(isOn(program), 'the second is ready');
  await program.stop();
  assert.deepEqual(second.map(isAlive), [false, false]);
  assert.deepEqual(opened.map((folder) => fs.existsSync(folder)), [false, false]);
});

test('a program that left the group goes with a crash of starfire Desktop also without a cgroup', { skip: process.platform !== 'linux' }, async (t) => {
  const { app, pids } = await startCrashingApp(t, 'stubborn', 'on-its-own');
  app.kill('SIGKILL');
  await until(() => !isAlive(pids[0]), 'it is gone');
});

test('a program that is not there is a problem, not a crash', async (t) => {
  t.mock.method(console, 'error', () => {});
  const { program } = build(t, [], { getCommand: () => ({ program: '/nowhere/arty', args: [], cwd: '/' }) });
  await program.start();
  await until(() => program.state().state === 'problem', 'it gives up');
});

test('the program is checked before every start, and one that fails the check is not started', async (t) => {
  t.mock.method(console, 'error', () => {});
  let checks = 0;
  const { program, logFile } = build(t, ['crashes'], {
    wrapCommand: async (command) => {
      checks += 1;
      if (checks === 3) throw new Error('it was changed');
      return command;
    },
  });
  await program.start();
  await until(() => program.state().state === 'problem', 'it gives up');
  assert.match(program.state().message, /it was changed/);
  assert.equal(pidsIn(logFile).length, 2);
});

test('switching off during the check starts nothing', async (t) => {
  let finishCheck;
  const { program, logFile } = build(t, [], { wrapCommand: (command) => new Promise((resolve) => { finishCheck = () => resolve(command); }) });
  const starting = program.start();
  await until(() => finishCheck, 'the check runs');
  await program.stop();
  finishCheck();
  await starting;
  assert.equal(program.isRunning(), false);
  assert.deepEqual(pidsIn(logFile), []);
});

function commandAfterStop(command, signals) {
  return (signal) => {
    signals.push(signal);
    return signals.length > 1 ? command : new Promise((resolve, reject) => { signal.addEventListener('abort', () => reject(signal.reason)); });
  };
}

test('switching off ends the check itself, and switching on again at once starts the program', async (t) => {
  const signals = [];
  const { program, logFile } = build(t, [], { getCommand: (signal) => commandAfterStop(command, signals)(signal), timings: { watchMs: 60000 } });
  const command = { program: process.execPath, args: [STAND_IN, logFile], cwd: path.dirname(logFile) };
  const starting = program.start();
  await until(() => signals.length === 1, 'the check runs');
  await program.stop();
  assert.equal(signals[0].aborted, true);
  await program.start();
  await starting;
  await until(isOn(program), 'it is ready');
  assert.equal(signals.length, 2);
});

test('a check that was ended by switching off is no problem to tell about', async (t) => {
  const signals = [];
  const { program, states } = build(t, [], { getCommand: commandAfterStop(null, signals) });
  const starting = program.start();
  await until(() => signals.length === 1, 'the check runs');
  await program.stop();
  await starting;
  assert.deepEqual(states, ['starting', 'off']);
});

async function killKeeperOfUnreadable(t, { program, logFile }) {
  await program.start();
  await until(isOn(program), 'it is ready');
  const pids = await until(() => pidsIn(logFile).length === 2 && pidsIn(logFile), 'both run');
  await new Promise((resolve) => setTimeout(resolve, SETTLED_MS));
  const realRead = fs.promises.readFile;
  t.mock.method(fs.promises, 'readFile', async (file, ...rest) => {
    if (file === `/proc/${pids[0]}/stat`) throw Object.assign(new Error('EACCES: made up'), { code: 'EACCES' });
    return realRead(file, ...rest);
  });
  process.kill(keeperIn(logFile), 'SIGKILL');
  return pids;
}

test('a start time that cannot be read holds up a stop only for a while, and the group of the program is ended', { skip: process.platform !== 'linux' }, async (t) => {
  t.mock.method(console, 'error', () => {});
  const { program, logFile, timesGone } = build(t, ['stubborn'], { openGroup: () => null, spawn: withPreload('otherShell.js') });
  const shell = path.join(path.dirname(logFile), 'shell');
  fs.writeFileSync(shell, '#!/bin/sh\nexec sleep 60\n', { mode: 0o755 });
  const pids = await killKeeperOfUnreadable(t, { program, logFile });
  await program.stop();
  assert.equal(program.state().state, 'off');
  assert.equal(timesGone(), 1);
  await until(() => !pids.some(isAlive), 'both are gone');
});

test('a process whose start time cannot be read and that is not in the group is left alone, and the stop goes on', { skip: process.platform !== 'linux' }, async (t) => {
  t.mock.method(console, 'error', () => {});
  const { program, logFile } = build(t, ['stubborn'], {
    openGroup: () => null, wrapCommand: (command) => ({ ...command, program: 'setsid', args: [command.program, ...command.args] }),
  });
  const [pid] = await killKeeperOfUnreadable(t, { program, logFile });
  await program.stop();
  assert.equal(isAlive(pid), true);
  assert.match(console.error.mock.calls.flatMap((call) => call.arguments).join(' '), /start time of process/);
});

test('while the old Arty Desktop runs nothing is started, and it says so', async (t) => {
  let isOldRunning = true;
  const { program, logFile } = build(t, [], { isOldArtyRunning: async () => isOldRunning, getOldArtyPort: () => 4567 });
  await program.start();
  assert.deepEqual(program.state(), { state: 'other', message: otherRuns(4567) });
  assert.match(program.state().message, /port 4567/);
  assert.match(program.state().message, /another program/);
  assert.deepEqual(pidsIn(logFile), []);
  isOldRunning = false;
  await until(isOn(program), 'it starts once the old one is gone');
  isOldRunning = true;
  await until(() => program.state().state === 'other', 'it makes room');
  assert.equal(isAlive(pidsIn(logFile)[0]), false);
  assert.equal(pidsIn(logFile).length, 1);
});

test('the old Arty Desktop is known by its own answer on its port', async (t) => {
  let answer = { proof: 'a'.repeat(64) };
  const server = http.createServer((request, response) => {
    if (answer === null) return;
    assert.match(request.url, /^\/whoami\?nonce=[0-9a-f]{32}$/);
    response.end(JSON.stringify(answer));
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address();
  const isOldArtyRunning = createOldArtyCheck({ getPort: () => port, answerMs: 200 });
  answer = null;
  assert.equal(await isOldArtyRunning(), false);
  answer = { hello: 'something else' };
  assert.equal(await isOldArtyRunning(), false);
  answer = { proof: 'a'.repeat(64) };
  assert.equal(await isOldArtyRunning(), true);
  answer = null;
  assert.equal(await isOldArtyRunning(), true);
  server.closeAllConnections();
  await new Promise((resolve) => server.close(resolve));
  assert.equal(await isOldArtyRunning(), false);
});

async function answering(t, answer) {
  const server = http.createServer(answer);
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  t.after(() => { server.closeAllConnections(); server.close(); });
  return server.address().port;
}

test('an answer without an end on the port of Arty Desktop is cut off early and is not Arty Desktop', async (t) => {
  let sent = 0;
  const piece = Buffer.alloc(64 * 1024, ' ');
  const port = await answering(t, (request, response) => {
    const more = () => { while (!response.destroyed && response.write(piece)) sent += piece.length; };
    response.on('drain', more);
    more();
  });
  const startedAt = Date.now();
  assert.equal(await createOldArtyCheck({ getPort: () => port, answerMs: 3000 })(), false);
  assert.ok(Date.now() - startedAt < 1500, 'it did not wait for the time to run out');
  assert.ok(sent < 16 * 1024 * 1024, `${sent} bytes were sent`);
});

test('an answer that drips in is given up on after its time', async (t) => {
  const port = await answering(t, (request, response) => {
    const timer = setInterval(() => response.write(' '), 20);
    response.on('close', () => clearInterval(timer));
  });
  const startedAt = Date.now();
  assert.equal(await createOldArtyCheck({ getPort: () => port, answerMs: 200 })(), false);
  assert.ok(Date.now() - startedAt < 1500);
});
