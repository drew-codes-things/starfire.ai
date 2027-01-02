const { execFile } = require('node:child_process');
const fs = require('node:fs/promises');
const path = require('node:path');
const { promisify } = require('node:util');
const { endTree } = require('./endTree');

const ASK_MS = 10000;
const HAS_ENDED = /^[ZX]/;
const STATE_AT = 0;
const START_TIME_AT = 19;

async function runQuietly(file, args) {
  const { stdout } = await promisify(execFile)(file, args, { cwd: path.dirname(file), env: { ...process.env, LC_ALL: 'C', TZ: 'UTC' }, timeout: ASK_MS, windowsHide: true });
  return stdout;
}

function isThere(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error.code !== 'ESRCH';
  }
}

async function askLinux(pid) {
  const stat = await fs.readFile(`/proc/${pid}/stat`, 'utf8');
  const fields = stat.slice(stat.lastIndexOf(')') + 2).split(' ');
  return { state: fields[STATE_AT], startedAt: fields[START_TIME_AT] };
}

async function askMac(pid, run) {
  const [, state, startedAt] = (await run('/bin/ps', ['-o', 'state=,lstart=', '-p', String(pid)])).trim().match(/^(\S+)\s+(.+)$/) || [];
  return { state, startedAt };
}

async function askWindows(pid, run) {
  const powershell = path.win32.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
  const startedAt = await run(powershell, ['-NoProfile', '-NonInteractive', '-Command', `(Get-Process -Id ${Number(pid)}).StartTime.ToFileTimeUtc()`]);
  return { state: '', startedAt: startedAt.trim() };
}

async function askSystem(pid, platform, run) {
  if (platform === 'win32') return askWindows(pid, run);
  return platform === 'darwin' ? askMac(pid, run) : askLinux(pid);
}

async function markOf(pid, { platform = process.platform, run = runQuietly } = {}) {
  if (!isThere(pid)) return null;
  try {
    const { state, startedAt } = await askSystem(pid, platform, run);
    if (HAS_ENDED.test(state)) return null;
    if (!startedAt) throw new Error('nothing was answered');
    return { pid, startedAt };
  } catch (error) {
    if (!isThere(pid)) return null;
    throw new Error(`The start time of process ${pid} could not be read: ${error.message}`);
  }
}

async function isMarkedAlive(mark) {
  const now = await markOf(mark.pid);
  return now !== null && now.startedAt === mark.startedAt;
}

async function endMarked(mark) {
  if (!(await isMarkedAlive(mark))) return;
  if (process.platform === 'win32') {
    endTree(mark.pid, (error) => console.error(`Arty could not be ended: ${error.message}`));
    return;
  }
  try {
    process.kill(mark.pid, 'SIGKILL');
  } catch (error) {
    if (error.code !== 'ESRCH') throw error;
  }
}

module.exports = { endMarked, isMarkedAlive, markOf };
