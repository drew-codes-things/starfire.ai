const test = require('node:test');
const assert = require('node:assert/strict');
const { ChildProcess, spawn } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const { endTree } = require('../src/endTree');
const { endMarked, isMarkedAlive, markOf } = require('../src/processMark');
const { isAlive, scratchFolder, until } = require('./fixtures/artyRig');

function sleeper(t) {
  const child = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { stdio: 'ignore' });
  t.after(() => child.kill('SIGKILL'));
  return child;
}

test('a process is known by its pid and its start time, and is ended by them', async (t) => {
  const child = sleeper(t);
  const mark = await markOf(child.pid);
  assert.equal(mark.pid, child.pid);
  assert.deepEqual(await markOf(child.pid), mark);
  assert.equal(await isMarkedAlive(mark), true);
  await endMarked(mark);
  await until(() => !isAlive(child.pid), 'it is gone');
  assert.equal(await isMarkedAlive(mark), false);
  assert.equal(await markOf(child.pid), null);
});

test('another process that got the same pid is never ended', async (t) => {
  const child = sleeper(t);
  const mark = { ...(await markOf(child.pid)), startedAt: 'at another time' };
  assert.equal(await isMarkedAlive(mark), false);
  await endMarked(mark);
  await new Promise((resolve) => setTimeout(resolve, 100));
  assert.equal(isAlive(child.pid), true);
});

test('a Mac is asked with ps and Windows with PowerShell', async () => {
  const asked = [];
  const run = (answer) => async (file, args) => { asked.push([file, args.at(-1)]); return answer; };
  assert.deepEqual(await markOf(process.pid, { platform: 'darwin', run: run('S    Thu Dec 24 10:00:00 2026\n') }), { pid: process.pid, startedAt: 'Thu Dec 24 10:00:00 2026' });
  assert.equal(await markOf(process.pid, { platform: 'darwin', run: run('Z    Thu Dec 24 10:00:00 2026\n') }), null);
  assert.deepEqual(await markOf(process.pid, { platform: 'win32', run: run('134110000000000000\r\n') }), { pid: process.pid, startedAt: '134110000000000000' });
  assert.equal(asked[0][0], '/bin/ps');
  assert.match(asked[2][0], /powershell\.exe$/);
  assert.ok(asked[2][1].includes(String(process.pid)));
});

test('a process that is there but cannot be read is an error, not a process that is gone', async () => {
  await assert.rejects(markOf(process.pid, { platform: 'darwin', run: async () => '' }), /start time/);
});

const HELPER_RUNS_MS = 50;
const WINDOWS_ONLY = { skip: process.platform !== 'win32' };

for (const [what, options, useProcess] of [['asked about', {}, markOf], ['ended with its tree', WINDOWS_ONLY, endTree]]) {
  test(`while a process is ${what}, the folder that was the current one can be removed`, options, async (t) => {
    const child = sleeper(t);
    const folder = scratchFolder(t);
    const before = process.cwd();
    process.chdir(folder);
    const done = useProcess(child.pid, assert.ifError);
    process.chdir(before);
    await delay(HELPER_RUNS_MS);
    fs.rmdirSync(folder);
    await done;
  });
}

for (const [what, program, work] of [
  ['the start time is read by PowerShell', 'powershell.exe', async (child) => assert.match((await markOf(child.pid)).startedAt, /^\d+$/)],
  ['a tree is ended by taskkill', 'taskkill.exe', async (child) => {
    endTree(child.pid, assert.ifError);
    await until(() => !isAlive(child.pid), 'it is gone');
  }],
]) {
  test(`${what}, which runs in its own folder of the system`, WINDOWS_ONLY, async (t) => {
    const child = sleeper(t);
    const started = t.mock.method(ChildProcess.prototype, 'spawn');
    await work(child);
    assert.deepEqual(started.mock.calls.map(({ arguments: [{ file }] }) => path.basename(file)), [program]);
    const [{ file, cwd }] = started.mock.calls[0].arguments;
    assert.equal(cwd, path.dirname(file));
  });
}
