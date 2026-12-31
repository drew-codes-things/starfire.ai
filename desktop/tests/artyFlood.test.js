const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { createArtyAsks } = require('../src/artyAsks');
const { createArtyProgram } = require('../src/artyProgram');
const { isAlive, scratchFolder, until } = require('./fixtures/artyRig');

const QUESTION = { type: 'ask', isSound: true, use: 'press', id: 1, title: 'Type', words: 'x', until: 45, read: [] };
const MOST_WAITING_BYTES = 1024 * 1024;

function build(t) {
  const time = { now: 0 };
  const refusals = [];
  const sent = [];
  let cards = 0;
  const asks = createArtyAsks({
    send: (message) => sent.push(message), card: { open: async () => { cards += 1; }, close() {} }, uses: { isAllowed: () => true }, refuseProgram: (message) => refusals.push(message), now: () => time.now,
  });
  t.after(() => asks.programGone());
  const askAt = (now, ask) => {
    time.now = now;
    asks.handleMessage({ ...QUESTION, ask });
    asks.handleMessage({ type: 'withdraw', ask });
  };
  return { asks, askAt, refusals, sent, cards: () => cards };
}

test('three hundred questions opened and withdrawn open one card, are told to wait a few times and stop the program', async (t) => {
  const { askAt, refusals, sent, cards } = build(t);
  for (let ask = 1; ask <= 300; ask += 1) askAt(ask, ask);
  assert.equal(cards(), 1);
  assert.deepEqual(sent, [2, 3, 4, 5, 6].map((ask) => ({ type: 'wait', ask, seconds: 1 })));
  assert.equal(refusals.length, 1);
  assert.match(refusals[0], /^Arty asked too many questions.*so it was ended\.$/);
});

test('twenty cards in a minute are shown, one a second; the next one is told how long to wait', async (t) => {
  const slow = build(t);
  for (let ask = 1; ask <= 20; ask += 1) slow.askAt(ask * 1000, ask);
  assert.deepEqual([slow.cards(), slow.refusals], [20, []]);
  slow.askAt(21000, 21);
  assert.deepEqual([slow.cards(), slow.sent], [20, [{ type: 'wait', ask: 21, seconds: 40 }]]);
  slow.askAt(61000, 22);
  assert.deepEqual([slow.cards(), slow.refusals], [21, []]);
  const patient = build(t);
  for (let ask = 1; ask <= 20; ask += 1) patient.askAt(ask * 1000, ask);
  patient.askAt(61000, 21);
  assert.deepEqual([patient.cards(), patient.refusals], [21, []]);
});

test('a program that comes back does not get a fresh count, one that was stopped for it and started by hand does', async (t) => {
  const { asks, askAt, refusals, sent, cards } = build(t);
  askAt(1000, 1);
  for (let start = 1; start <= 6; start += 1) {
    asks.programGone();
    assert.equal(refusals.length, 0);
    askAt(1500, 1);
  }
  assert.deepEqual([cards(), sent.length, refusals.length], [1, 5, 1]);
  asks.programGone();
  askAt(1600, 1);
  assert.deepEqual([cards(), refusals.length], [2, 1]);
});

const SAYS_READY = `
const crypto = require('node:crypto');
const fs = require('node:fs');
let unread = '';
process.stdin.on('data', (chunk) => {
  unread += chunk;
  if (!unread.includes('\\n')) return;
  process.stdin.removeAllListeners('data').pause();
  const { secret } = JSON.parse(unread.split('\\n')[0]);
  console.log(JSON.stringify({ type: 'ready', version: 2, proof: crypto.createHmac('sha256', secret).update('starfire-arty-parts:ready').digest('hex') }));
  fs.writeFileSync(process.argv[1], process.pid + ' ' + process.ppid);
  setInterval(() => {}, 1000);
});`;

function memoryOf(pid) {
  const [, kilobytes = 0] = fs.readFileSync(`/proc/${pid}/status`, 'utf8').match(/VmRSS:\s+(\d+)/) || [];
  return Number(kilobytes) * 1024;
}

for (const isKeeperHeld of [false, true]) {
  test(`what a program does not read is bounded${isKeeperHeld ? ', also when it holds its keeper still' : ''}, and then it is stopped`, { skip: process.platform !== 'linux' }, async (t) => {
    t.mock.method(console, 'error', () => {});
    const folder = scratchFolder(t);
    const program = createArtyProgram({
      getCommand: () => ({ program: process.execPath, args: ['-e', SAYS_READY, `${folder}/pids`], cwd: folder }), isOldArtyRunning: async () => false, timings: { watchMs: 1000, graceMs: 300 },
    });
    t.after(() => program.stop());
    await program.start();
    await until(() => program.state().state === 'on' && fs.existsSync(`${folder}/pids`), 'it is ready');
    const [pid, keeper] = fs.readFileSync(`${folder}/pids`, 'utf8').split(' ').map(Number);
    if (isKeeperHeld) process.kill(keeper, 'SIGSTOP');
    const before = isKeeperHeld ? 0 : memoryOf(keeper);
    let most = 0;
    let sent = 0;
    const line = { type: 'answer', ask: 1, allowed: false, filler: 'x'.repeat(16 * 1024) };
    while (sent < 64 * MOST_WAITING_BYTES && program.send(line)) {
      sent += line.filler.length;
      if (sent % MOST_WAITING_BYTES === 0) await new Promise((resolve) => setTimeout(resolve, 10));
      if (!isKeeperHeld && isAlive(keeper)) most = Math.max(most, memoryOf(keeper) - before);
    }
    assert.ok(sent < 8 * MOST_WAITING_BYTES, `${sent} bytes were taken`);
    await until(() => program.state().state === 'problem' && !program.isRunning(), 'it is stopped');
    assert.match(program.state().message, /does not read what starfire Desktop answers.*so it was ended\.$/);
    assert.equal(isAlive(pid), false);
    assert.ok(most < 32 * MOST_WAITING_BYTES, `${most} bytes more were held`);
  });
}
