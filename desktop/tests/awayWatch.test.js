const test = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { createAwayWatch } = require('../src/awayWatch');
const { createSessionCheck } = require('../src/sessionState');
const { until } = require('./fixtures/artyRig');

function build(t, { isSessionAway = async () => false } = {}) {
  const powerMonitor = Object.assign(new EventEmitter(), { idleState: 'active', getSystemIdleState: () => powerMonitor.idleState });
  const seen = { stops: 0, ends: 0, isInUse: false };
  const watch = createAwayWatch({
    powerMonitor, isInUse: () => seen.isInUse, stopUses: () => { seen.stops += 1; }, endProgram: () => { seen.ends += 1; }, isSessionAway, everyMs: 10,
  });
  watch.register();
  t.after(() => { seen.isInUse = false; watch.refresh(); });
  return { powerMonitor, seen, watch };
}

test('a lock, sleep or another user stops every use, and coming back starts nothing', (t) => {
  for (const event of ['lock-screen', 'suspend', 'user-did-resign-active']) {
    const { powerMonitor, seen } = build(t);
    powerMonitor.emit(event);
    assert.equal(seen.stops, 1, event);
    for (const back of ['resume', 'unlock-screen', 'user-did-become-active']) powerMonitor.emit(back);
    assert.deepEqual([seen.stops, seen.ends], [1, 0], event);
  }
});

test('a program that is still stopping when the computer wakes is ended', (t) => {
  const { powerMonitor, seen } = build(t);
  seen.isInUse = true;
  powerMonitor.emit('suspend');
  powerMonitor.emit('resume');
  assert.deepEqual([seen.stops, seen.ends], [1, 1]);
});

test('while Arty is in use a locked screen or a session that is not in front is noticed without an event', async (t) => {
  const locked = build(t);
  locked.seen.isInUse = true;
  locked.watch.refresh();
  locked.powerMonitor.idleState = 'locked';
  await until(() => locked.seen.stops > 0, 'the lock is noticed');
  let isAway = false;
  const switched = build(t, { isSessionAway: async () => isAway });
  switched.seen.isInUse = true;
  switched.watch.refresh();
  await new Promise((resolve) => setTimeout(resolve, 50));
  assert.equal(switched.seen.stops, 0);
  isAway = true;
  await until(() => switched.seen.stops > 0, 'the switch is noticed');
});

test('nothing is asked while Arty is not in use', async (t) => {
  let asked = 0;
  const { seen, watch } = build(t, { isSessionAway: async () => { asked += 1; return false; } });
  watch.refresh();
  await new Promise((resolve) => setTimeout(resolve, 50));
  assert.equal(asked, 0);
  seen.isInUse = true;
  watch.refresh();
  watch.refresh();
  await until(() => asked > 1, 'it is asked');
  seen.isInUse = false;
  watch.refresh();
  await new Promise((resolve) => setTimeout(resolve, 30));
  const before = asked;
  await new Promise((resolve) => setTimeout(resolve, 50));
  assert.equal(asked, before);
});

test('on Linux the session is away when it is locked or not in front, and not when that cannot be read', async (t) => {
  t.mock.method(console, 'error', () => {});
  const answers = { 'show-user': '3\n', 'show-session': '' };
  const asked = [];
  const run = async (args) => { asked.push(args); return answers[args[0]]; };
  const check = (session, options = {}) => { answers['show-session'] = session; return createSessionCheck({ platform: 'linux', env: {}, run, ...options })(); };
  assert.equal(await check('Active=yes\nLockedHint=no\n'), false);
  assert.equal(asked[1][1], '3');
  assert.equal(await check('Active=yes\nLockedHint=yes\n'), true);
  assert.equal(await check('Active=no\nLockedHint=no\n'), true);
  asked.length = 0;
  await check('Active=yes\nLockedHint=no\n', { env: { XDG_SESSION_ID: '7' } });
  assert.deepEqual(asked.map(([command, session]) => [command, session]), [['show-session', '7']]);
  const broken = createSessionCheck({ platform: 'linux', env: {}, run: async () => { throw new Error('no loginctl'); } });
  assert.deepEqual([await broken(), await broken()], [false, false]);
  assert.equal(console.error.mock.callCount(), 1);
  assert.equal(await createSessionCheck({ platform: 'darwin', run: async () => assert.fail('asked') })(), false);
});

test('a desktop is known to tell about a lock only when it is one that does and loginctl answers', async (t) => {
  t.mock.method(console, 'error', () => {});
  let isBroken = false;
  const run = async () => { if (isBroken) throw new Error('no loginctl'); return 'Active=yes\nLockedHint=no\n'; };
  const check = (desktop, platform = 'linux') => createSessionCheck({ platform, env: { XDG_SESSION_ID: '7', XDG_CURRENT_DESKTOP: desktop }, run });
  for (const [desktop, tells] of [['KDE', true], ['ubuntu:GNOME', true], ['XFCE', false], ['sway', false], ['', false], [undefined, false]]) assert.equal(check(desktop).tellsLock(), tells, desktop);
  for (const platform of ['darwin', 'win32']) assert.equal(check(undefined, platform).tellsLock(), true);
  const kde = check('KDE');
  isBroken = true;
  await kde();
  assert.equal(kde.tellsLock(), false);
  isBroken = false;
  await kde();
  assert.equal(kde.tellsLock(), true);
});
