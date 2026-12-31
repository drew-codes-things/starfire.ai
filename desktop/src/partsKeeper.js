const { spawn } = require('node:child_process');
const fs = require('node:fs');
const net = require('node:net');
const { endTree } = require('./endTree');
const { LET_GO_MS } = require('./letGo');
const { markOf } = require('./processMark');
const { endRunGroup, joinRunGroup } = require('./runGroup');
const { MOST_UNREAD_BYTES, NOT_READ_CODE } = require('./unreadLimit');

const NOT_STARTED = 127;
const NO_SHELL = 126;
const MARK_PIPE = 3;
const APP_PIPE = 4;
const LOOK_EVERY_MS = 300;
const IS_DUMPING = /^CoreDumping:\s*1$/m;
const END_GROUP_WITH_KEEPER = `
trap "" TERM INT HUP
read -r _
sleep "$2"
if [ -n "$1" ]; then
  echo 1 > "$1/cgroup.kill"
  for _ in 1 2 3 4 5; do rmdir "$1" && break; sleep 0.1; done
fi
kill -KILL 0
`;
const [graceText, runGroup, program, ...args] = process.argv.slice(2);
const isWindows = process.platform === 'win32';
const { ELECTRON_RUN_AS_NODE, ...env } = process.env;
const app = process.ppid;
let isEnding = false;
let isAppGone = false;
let hasUnread = false;
let child = null;

function endGroup() {
  if (isWindows) {
    endTree(child.pid, () => child.kill('SIGKILL'));
    return;
  }
  if (runGroup) endRunGroup(runGroup);
  if (child) child.kill('SIGKILL');
  process.kill(-process.pid, 'SIGKILL');
}

function endSoon() {
  if (isEnding) return;
  isEnding = true;
  if (child) child.stdin.end();
  setTimeout(endGroup, Number(graceText));
}

function endWithoutApp() {
  if (isAppGone) return;
  isAppGone = true;
  isEnding = true;
  if (child) child.stdin.end();
  setTimeout(endGroup, LET_GO_MS);
}

function endUnread() {
  isEnding = true;
  hasUnread = true;
  if (!isWindows) process.exit(NOT_READ_CODE);
  endGroup();
}

function passOn(chunk) {
  if (isEnding) return;
  if (child.stdin.writableLength + chunk.length > MOST_UNREAD_BYTES) endUnread();
  else child.stdin.write(chunk);
}

function hasAppCrashed() {
  try {
    return IS_DUMPING.test(fs.readFileSync(`/proc/${app}/status`, 'utf8'));
  } catch (error) {
    if (error.code === 'ENOENT' || error.code === 'ESRCH') return true;
    throw error;
  }
}

async function tellWhoRuns() {
  const mark = await markOf(child.pid);
  if (mark) fs.writeSync(MARK_PIPE, JSON.stringify(mark));
  fs.closeSync(MARK_PIPE);
}

function endAfterProgram(code) {
  if (!isWindows) endGroup();
  if (hasUnread) process.exit(NOT_READ_CODE);
  process.exit(code === null ? 1 : code);
}

function startProgram() {
  if (isEnding) return;
  child = spawn(program, args, { env, stdio: ['pipe', 'inherit', 'inherit'], shell: false, windowsHide: true });
  if (child.pid !== undefined) tellWhoRuns().catch((error) => { console.error(error.message); endSoon(); });
  child.on('error', () => process.exit(NOT_STARTED));
  child.on('exit', (code, signal) => {
    if (signal && !isEnding && !isWindows) setTimeout(() => endAfterProgram(code), LET_GO_MS);
    else endAfterProgram(code);
  });
  child.stdin.on('error', () => {});
  process.stdin.on('data', passOn);
  for (const event of ['end', 'close', 'error']) process.stdin.on(event, endSoon);
}

function startShellThenProgram() {
  const shell = spawn('/bin/sh', ['-c', END_GROUP_WITH_KEEPER, 'sh', runGroup, String(LET_GO_MS / 1000)], { env: {}, stdio: ['pipe', 'ignore', 'ignore'] });
  shell.on('error', () => process.exit(NO_SHELL));
  shell.on('spawn', () => {
    if (runGroup) joinRunGroup(runGroup);
    startProgram();
  });
  shell.on('exit', endGroup);
}

for (const signal of ['SIGTERM', 'SIGINT', 'SIGHUP']) process.on(signal, endSoon);
new net.Socket({ fd: APP_PIPE }).on('error', endWithoutApp).on('close', endWithoutApp).resume();
if (process.platform === 'linux') setInterval(() => { if (hasAppCrashed()) endWithoutApp(); }, LOOK_EVERY_MS);
if (isWindows) startProgram();
else startShellThenProgram();
