const test = require('node:test');
const assert = require('node:assert/strict');
const { ADDRESS, loadPagePreload, settingsUrl, startDesktop } = require('./fixtures/desktopRig');
const { isAlive, messagesIn, pidsIn, scratchFolder, until } = require('./fixtures/artyRig');
const { CHANNELS } = require('../src/ipc');
const { ARTY_CHANNELS } = require('../src/webBridge');
const { SETTLE_MS } = require('../src/userGesture');

const skip = process.platform === 'win32';
const PAGE = { url: `${ADDRESS}/`, parent: null };
const OTHER_SITE = 'https://attacker.example.net/';
const HOSTILE_FRAMES = {
  'the starfire page calling a channel by hand': PAGE,
  'a changed page that says it is the settings': { url: settingsUrl, parent: null },
  'a changed page that says it is the sign': { url: settingsUrl.replace('settings.html', 'arty-sign.html'), parent: null },
  'a frame of another site': { url: OTHER_SITE, parent: PAGE },
  'a frame of the same site': { url: PAGE.url, parent: PAGE },
  'the window after a navigation': { url: OTHER_SITE, parent: null },
  'a frame that is gone': null,
};
const PAYLOADS = [[], [{}], [true], ['listen'], [{ use: 'listen', mode: 'once' }], [{ use: 'press', mode: 'until-stopped' }], [{ artyParts: true }], [{ type: 'allow', use: 'look', mode: 'once', id: 1 }]];
const isForThePage = (channel) => channel.startsWith('starfire-web:');

function settle() {
  return new Promise((resolve) => setTimeout(resolve, SETTLE_MS + 50));
}

async function startWithArty(t, options = {}) {
  let desktop = null;
  t.after(() => desktop && desktop.quit());
  desktop = await startDesktop(t, { userData: scratchFolder(t), isOn: true, isInstalled: true, ...options });
  await until(() => desktop.trays[0].toolTip === 'starfire: Arty is ready', 'Arty is ready');
  return desktop;
}

async function openSettings(desktop) {
  desktop.trays[0].menu.find(({ label }) => label === 'Settings').click();
  await settle();
}

function allowsTold(desktop) {
  return messagesIn(desktop.logFile).filter(({ type }) => type === 'allow');
}

for (const [who, senderFrame] of Object.entries(HOSTILE_FRAMES)) {
  test(`${who} reaches nothing on any channel, even right after a click`, { skip }, async (t) => {
    const desktop = await startWithArty(t);
    await openSettings(desktop);
    const sender = desktop.main.webContents;
    for (const [channel, handler] of desktop.handlers) {
      for (const payload of PAYLOADS) {
        desktop.click(desktop.main);
        const isRefused = await Promise.resolve().then(() => handler({ sender, senderFrame }, ...payload)).then(() => false, (error) => /Refused/.test(error.message));
        if (!isForThePage(channel)) assert.equal(isRefused, true, channel);
      }
    }
    assert.deepEqual(allowsTold(desktop), []);
    assert.equal(desktop.windowAt('arty-sign.html'), undefined);
    assert.deepEqual(desktop.dialogs, []);
    assert.equal(desktop.config().artyParts, true);
    assert.equal(desktop.trays[0].toolTip, 'starfire: Arty is ready');
    assert.equal(pidsIn(desktop.logFile).length, 1);
  });
}

const SETTINGS_ONLY = Object.entries(CHANNELS).filter(([name]) => /^(arty|link)/.test(name)).map(([, channel]) => channel);

async function isRefusedFrom(desktop, channel, event) {
  return Promise.resolve().then(() => desktop.handlers.get(channel)(event, {})).then(() => false, (error) => /only the settings page/.test(error.message));
}

test('another window of the app that says it shows the settings page is refused', { skip }, async (t) => {
  const desktop = await startWithArty(t);
  await openSettings(desktop);
  desktop.trays[0].menu.find(({ label }) => label && label.startsWith('Quick ask')).click();
  const other = desktop.windows.find((window) => window !== desktop.main && window !== desktop.windowAt('settings.html'));
  assert.ok(other);
  assert.equal(SETTINGS_ONLY.length, 13);
  for (const channel of SETTINGS_ONLY) assert.equal(await isRefusedFrom(desktop, channel, { sender: other.webContents, senderFrame: { url: settingsUrl, parent: null } }), true, channel);
});

test('the settings window is refused once it shows another page of the app, and so is a frame inside it', { skip }, async (t) => {
  const desktop = await startWithArty(t);
  await openSettings(desktop);
  const sender = desktop.windowAt('settings.html').webContents;
  const frames = [{ url: settingsUrl.replace('settings.html', 'connect.html'), parent: null }, { url: settingsUrl, parent: { url: settingsUrl, parent: null } }];
  for (const channel of SETTINGS_ONLY) {
    for (const senderFrame of frames) assert.equal(await isRefusedFrom(desktop, channel, { sender, senderFrame }), true, channel);
  }
  assert.equal((await desktop.fromSettings(CHANNELS.artyView)).isOn, true);
});

test('the page can only ask for the state and, after a click, open the settings', { skip }, async (t) => {
  const desktop = await startWithArty(t);
  const { starfireDesktopArty } = loadPagePreload(desktop, PAGE);
  assert.deepEqual(Object.keys(starfireDesktopArty).sort(), ['openSettings', 'state']);
  assert.deepEqual(await starfireDesktopArty.state('listen'), { state: 'on' });
  assert.equal((await starfireDesktopArty.openSettings()).ok, false);
  assert.equal(desktop.windowAt('settings.html'), undefined);
  desktop.click(desktop.main);
  assert.deepEqual(await starfireDesktopArty.openSettings({ use: 'listen' }), { ok: true });
  assert.ok(desktop.windowAt('settings.html'));
  for (const frame of [HOSTILE_FRAMES['a frame of another site'], HOSTILE_FRAMES['the window after a navigation']]) {
    assert.equal('starfireDesktopArty' in loadPagePreload(desktop, frame), false);
    for (const channel of [ARTY_CHANNELS.state, ARTY_CHANNELS.settings]) await assert.rejects(desktop.handlers.get(channel)({ sender: desktop.main.webContents, senderFrame: frame }, {}), /Refused/);
  }
});

test('the page cannot navigate to the settings or open them in a popup', { skip }, async (t) => {
  const desktop = await startWithArty(t);
  const before = desktop.windows.length;
  for (const url of [settingsUrl, OTHER_SITE, 'javascript:alert(1)', 'data:text/html,x']) {
    desktop.click(desktop.main);
    let isHeld = false;
    desktop.main.webContents.emit('will-navigate', { url, isMainFrame: true, preventDefault: () => { isHeld = true; } });
    assert.equal(isHeld, true, url);
    assert.deepEqual(desktop.main.openHandler({ url }), { action: 'deny' }, url);
  }
  assert.equal(desktop.windows.length, before);
});

test('a click that was meant for the page does not count in settings the page just opened', { skip }, async (t) => {
  const desktop = await startWithArty(t);
  desktop.click(desktop.main);
  await loadPagePreload(desktop, PAGE).starfireDesktopArty.openSettings();
  const settings = desktop.windowAt('settings.html');
  desktop.click(settings);
  assert.equal((await desktop.fromSettings(CHANNELS.artyAllow, { use: 'listen', mode: 'once' })).ok, false);
  await settle();
  assert.equal((await desktop.fromSettings(CHANNELS.artyAllow, { use: 'listen', mode: 'once' })).ok, false);
  desktop.click(settings);
  assert.deepEqual(await desktop.fromSettings(CHANNELS.artyAllow, { use: 'listen', mode: 'once' }), { ok: true });
  settings.focus();
  desktop.click(settings);
  assert.equal((await desktop.fromSettings(CHANNELS.artyAllow, { use: 'look', mode: 'once' })).ok, false);
});

test('one click in the settings allows one thing, with the sign up, until it is stopped in the tray', { skip }, async (t) => {
  const desktop = await startWithArty(t);
  await openSettings(desktop);
  desktop.click(desktop.windowAt('settings.html'));
  assert.deepEqual(await desktop.fromSettings(CHANNELS.artyAllow, { use: 'listen', mode: 'until-stopped' }), { ok: true });
  assert.equal((await desktop.fromSettings(CHANNELS.artyAllow, { use: 'press', mode: 'until-stopped' })).ok, false);
  await until(() => allowsTold(desktop).length === 1, 'the program is told');
  assert.equal(desktop.windowAt('arty-sign.html').isVisible(), true);
  assert.equal(desktop.trays.length, 1);
  assert.equal(desktop.trays[0].toolTip, 'starfire: Arty is listening');
  desktop.trays[0].menu.find(({ label }) => label === 'Stop Arty now').click();
  await until(() => !desktop.windowAt('arty-sign.html'), 'the sign is gone');
  assert.equal(messagesIn(desktop.logFile).at(-1).type, 'stop');
  assert.equal(desktop.trays[0].toolTip, 'starfire: Arty is ready');
});

test('a program that ignores the stop is ended while the sign is still up', { skip }, async (t) => {
  t.mock.method(console, 'error', () => {});
  const desktop = await startWithArty(t, { habits: ['deaf', 'stubborn'] });
  await openSettings(desktop);
  desktop.click(desktop.windowAt('settings.html'));
  await desktop.fromSettings(CHANNELS.artyAllow, { use: 'press', mode: 'until-stopped' });
  const pids = pidsIn(desktop.logFile);
  await desktop.fromSettings(CHANNELS.artyStop, 'press');
  assert.ok(desktop.windowAt('arty-sign.html'));
  await until(() => !desktop.windowAt('arty-sign.html'), 'the sign is gone');
  await until(() => !pids.some(isAlive), 'the program is gone');
});

test('a program changed on the disk is not started, and the settings say so', { skip }, async (t) => {
  const userData = scratchFolder(t);
  let desktop = null;
  t.after(() => desktop && desktop.quit());
  desktop = await startDesktop(t, { userData, isOn: true, isInstalled: true, programEnd: '\nprocess.title = "changed";' });
  await until(() => desktop.trays[0].toolTip.includes('problem'), 'it is refused');
  await openSettings(desktop);
  assert.match((await desktop.fromSettings(CHANNELS.artyView)).message, /changed after it was installed/);
  assert.deepEqual(pidsIn(desktop.logFile), []);
});

test('a lock, sleep or a switch of user stops a use for good, and the program is told', { skip }, async (t) => {
  const desktop = await startWithArty(t);
  await openSettings(desktop);
  const stopsTold = () => messagesIn(desktop.logFile).filter(({ type }) => type === 'stop').length;
  const waysToLeave = [() => desktop.powerMonitor.emit('lock-screen'), () => desktop.powerMonitor.emit('suspend'), () => { desktop.answers.isSessionAway = true; }];
  for (const [index, leave] of waysToLeave.entries()) {
    desktop.click(desktop.windowAt('settings.html'));
    assert.deepEqual(await desktop.fromSettings(CHANNELS.artyAllow, { use: 'listen', mode: 'until-stopped' }), { ok: true });
    leave();
    await until(() => stopsTold() === index + 1 && !desktop.windowAt('arty-sign.html'), 'it is stopped');
    desktop.answers.isSessionAway = false;
    for (const back of ['resume', 'unlock-screen']) desktop.powerMonitor.emit(back);
  }
  assert.deepEqual((await desktop.fromSettings(CHANNELS.artyView)).uses, []);
  assert.equal(allowsTold(desktop).length, 3);
  assert.equal(pidsIn(desktop.logFile).length, 1);
});

const NO_X11 = {
  'with STARFIRE_WAYLAND=1': { ozones: ['wayland', ''], wayland: '1', reason: /Wayland.*without STARFIRE_WAYLAND=1/ },
  'without the launcher': { ozones: ['wayland', ''], reason: /without its launcher.*Wayland.*app menu/ },
  'on another display system on purpose': { ozones: ['headless', 'wayland'], isInArguments: true, reason: /Wayland.*without --ozone-platform/ },
};

for (const [how, { ozones, wayland = '', isInArguments = false, reason }] of Object.entries(NO_X11)) {
  test(`started ${how}, where the sign cannot be kept in sight, no use starts and the settings say the true reason`, { skip: process.platform !== 'linux' }, async (t) => {
    const plainArguments = process.argv;
    t.after(() => { process.argv = plainArguments; delete process.env.STARFIRE_WAYLAND; });
    process.env.STARFIRE_WAYLAND = wayland;
    const desktop = await startWithArty(t);
    await openSettings(desktop);
    assert.equal('notes' in (await desktop.fromSettings(CHANNELS.artyView)), false);
    for (const ozone of ozones) {
      desktop.answers.ozone = ozone;
      process.argv = isInArguments ? [...plainArguments, `--ozone-platform=${ozone}`] : plainArguments;
      desktop.click(desktop.windowAt('settings.html'));
      const { ok, error } = await desktop.fromSettings(CHANNELS.artyAllow, { use: 'listen', mode: 'once' });
      assert.equal(ok, false);
      assert.match(error, reason);
      assert.equal(/STARFIRE_WAYLAND/.test(error), wayland !== '');
      assert.deepEqual((await desktop.fromSettings(CHANNELS.artyView)).notes, [error]);
    }
    assert.deepEqual(allowsTold(desktop), []);
    assert.equal(desktop.windowAt('arty-sign.html'), undefined);
  });
}

test('the settings say when this desktop does not tell about a locked screen', { skip }, async (t) => {
  const desktop = await startWithArty(t);
  await openSettings(desktop);
  desktop.answers.tellsLock = false;
  const { notes } = await desktop.fromSettings(CHANNELS.artyView);
  assert.equal(notes.length, 1);
  assert.match(notes[0], /locked/);
});

test('quitting waits for the program and leaves none behind', { skip }, async (t) => {
  const desktop = await startWithArty(t);
  const [pid] = pidsIn(desktop.logFile);
  assert.equal(await desktop.quit(), true);
  assert.equal(isAlive(pid), false);
  assert.equal(desktop.config().artyParts, true);
});

test('with no voice parts for this version the switch says so in one sentence and stays off', { skip }, async (t) => {
  const desktop = await startDesktop(t, { userData: scratchFolder(t), hasParts: false });
  await openSettings(desktop);
  desktop.click(desktop.windowAt('settings.html'));
  assert.deepEqual(await desktop.fromSettings(CHANNELS.artySwitch, true), { ok: false, error: 'This version of starfire Desktop has no voice parts yet.' });
  assert.equal(desktop.config().artyParts, false);
  assert.deepEqual(desktop.dialogs, []);
  assert.equal(desktop.trays[0].toolTip, 'starfire');
});

test('the switch asks once with the size and the place, and No downloads nothing', { skip }, async (t) => {
  const userData = scratchFolder(t);
  const desktop = await startDesktop(t, { userData });
  await openSettings(desktop);
  assert.equal((await desktop.fromSettings(CHANNELS.artySwitch, true)).ok, false);
  assert.deepEqual(desktop.dialogs, []);
  desktop.click(desktop.windowAt('settings.html'));
  assert.equal((await desktop.fromSettings(CHANNELS.artySwitch, true)).ok, false);
  assert.equal(desktop.dialogs.length, 1);
  const { message, detail, defaultId, buttons } = desktop.dialogs[0];
  assert.match(message, /500 MB/);
  assert.match(detail, /900 MB/);
  assert.ok(detail.includes(`${userData}/arty-parts`));
  assert.equal(buttons[defaultId], 'Cancel');
  assert.equal(desktop.config().artyParts, false);
  assert.equal((await desktop.fromSettings(CHANNELS.artyView)).hasFiles, false);
});

test('with the switch off and the parts installed nothing of Arty starts and the screen lock is not asked for', { skip }, async (t) => {
  const desktop = await startDesktop(t, { userData: scratchFolder(t), isInstalled: true, isSetUp: true });
  t.after(() => desktop.quit());
  await settle();
  assert.equal(desktop.trays[0].toolTip, 'starfire');
  assert.deepEqual(pidsIn(desktop.logFile), []);
  assert.deepEqual(desktop.windows.filter(({ file }) => file && /arty/.test(file)), []);
  assert.equal(desktop.answers.timesSessionAsked, 0);
  assert.equal(await desktop.quit(), false);
});

test('the screen lock is asked for once when Arty is switched on', { skip }, async (t) => {
  let desktop = null;
  t.after(() => desktop && desktop.quit());
  desktop = await startDesktop(t, { userData: scratchFolder(t), isInstalled: true, isSetUp: true });
  await openSettings(desktop);
  assert.equal(desktop.answers.timesSessionAsked, 0);
  desktop.click(desktop.windowAt('settings.html'));
  assert.deepEqual(await desktop.fromSettings(CHANNELS.artySwitch, true), { ok: true });
  await until(() => desktop.trays[0].toolTip === 'starfire: Arty is ready', 'Arty is ready');
  assert.equal(desktop.answers.timesSessionAsked, 1);
});

test('off stops the program and keeps the files, remove deletes them', { skip }, async (t) => {
  const desktop = await startWithArty(t);
  await openSettings(desktop);
  const [pid] = pidsIn(desktop.logFile);
  assert.equal((await desktop.fromSettings(CHANNELS.artySwitch, false)).ok, true);
  assert.equal(isAlive(pid), false);
  assert.deepEqual(await desktop.fromSettings(CHANNELS.artyView), { isOn: false, state: 'off', message: '', progress: null, hasFiles: true, uses: [] });
  desktop.click(desktop.windowAt('settings.html'));
  desktop.answers.dialog = 0;
  assert.equal((await desktop.fromSettings(CHANNELS.artyRemove)).ok, true);
  assert.equal((await desktop.fromSettings(CHANNELS.artyView)).hasFiles, false);
  assert.ok(desktop.config().address);
});
