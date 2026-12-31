const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { autostartEntry, autostartFilePath, applyAutostart, HIDDEN_FLAG, programPath } = require('../src/autostart');
const { scratchFolder } = require('./fixtures/artyRig');
const { startDesktop } = require('./fixtures/desktopRig');

test('the entry starts the app hidden in the tray', () => {
  const entry = autostartEntry({ execPath: '/home/me/Applications/starfire.AppImage' });
  assert.match(entry, /^\[Desktop Entry\]\n/);
  assert.match(entry, /^Type=Application$/m);
  assert.match(entry, /^Name=starfire$/m);
  assert.ok(entry.split('\n').includes(`Exec="/home/me/Applications/starfire.AppImage" ${HIDDEN_FLAG}`));
  assert.match(entry, /^X-GNOME-Autostart-enabled=true$/m);
  assert.match(entry, /^Terminal=false$/m);
});

test('a path with spaces or quotes is escaped for the Exec line', () => {
  const entry = autostartEntry({ execPath: '/home/me/My Apps/star"fire.AppImage' });
  assert.ok(entry.split('\n').includes(`Exec="/home/me/My Apps/star\\\\"fire.AppImage" ${HIDDEN_FLAG}`));
});

test('a path with a dollar sign, a backtick or a backslash is escaped for the Exec line', () => {
  const entry = autostartEntry({ execPath: '/home/me/a$b`c\\d' });
  assert.ok(entry.split('\n').includes(String.raw`Exec="/home/me/a\\$b\\` + '`' + String.raw`c\\\\d" ${HIDDEN_FLAG}`));
});

test('a percent sign in a path is doubled, so that it is no field code of the Exec line', () => {
  const entry = autostartEntry({ execPath: '/home/me/50%u/starfire' });
  assert.ok(entry.split('\n').includes(`Exec="/home/me/50%%u/starfire" ${HIDDEN_FLAG}`));
});

test('a path that could add lines to the entry is refused', () => {
  assert.throws(() => autostartEntry({ execPath: '/a\nExec=evil' }), /path/i);
  assert.throws(() => autostartEntry({ execPath: '/a\rExec=evil' }), /path/i);
  assert.throws(() => autostartEntry({ execPath: '/a\0b' }), /path/i);
  assert.throws(() => autostartEntry({ execPath: undefined }), /path/i);
  assert.throws(() => autostartEntry({ execPath: '' }), /path/i);
  assert.throws(() => autostartEntry({ execPath: 'relative/path' }), /path/i);
});

test('the autostart file lives in the XDG config folder', () => {
  assert.equal(autostartFilePath({ XDG_CONFIG_HOME: '/x/config' }, '/home/me'), path.join('/x/config', 'autostart', 'starfire-desktop.desktop'));
  assert.equal(autostartFilePath({}, '/home/me'), path.join('/home/me', '.config', 'autostart', 'starfire-desktop.desktop'));
  assert.equal(autostartFilePath({ XDG_CONFIG_HOME: 'relative' }, '/home/me'), path.join('/home/me', '.config', 'autostart', 'starfire-desktop.desktop'));
});

function fakeFs() {
  const files = new Map();
  return {
    files,
    mkdirSync() {},
    writeFileSync(file, content) { files.set(file, content); },
    rmSync(file) { files.delete(file); },
    existsSync(file) { return files.has(file); },
  };
}

test('turning it on writes the entry and turning it off removes it', () => {
  const fsImpl = fakeFs();
  const file = path.join('/home/me', '.config', 'autostart', 'starfire-desktop.desktop');
  applyAutostart({ enabled: true, platform: 'linux', fsImpl, env: {}, home: '/home/me', execPath: '/opt/starfire' });
  assert.match(fsImpl.files.get(file), /Exec="\/opt\/starfire" --hidden/);
  applyAutostart({ enabled: false, platform: 'linux', fsImpl, env: {}, home: '/home/me', execPath: '/opt/starfire' });
  assert.equal(fsImpl.files.has(file), false);
});

test('turning it off when it was never on does nothing and does not fail', () => {
  const fsImpl = fakeFs();
  applyAutostart({ enabled: false, platform: 'linux', fsImpl, env: {}, home: '/home/me', execPath: '/opt/starfire' });
  assert.equal(fsImpl.files.size, 0);
});

test('on Windows and macOS the login item setting is used', () => {
  const fsImpl = fakeFs();
  const calls = [];
  const app = { setLoginItemSettings: (settings) => calls.push(settings) };
  applyAutostart({ enabled: true, platform: 'win32', fsImpl, app });
  assert.deepEqual(calls, [{ openAtLogin: true, args: [HIDDEN_FLAG] }]);
  assert.equal(fsImpl.files.size, 0);
});

test('the program to start is the AppImage, else the launcher beside the real program, else the program itself', () => {
  const REAL = '/opt/starfire/starfire.bin';
  const isThere = (file) => file === '/opt/starfire/starfire';
  assert.equal(programPath({ env: {}, execPath: REAL, isThere }), '/opt/starfire/starfire');
  assert.equal(programPath({ env: {}, execPath: REAL, isThere: () => false }), REAL);
  assert.equal(programPath({ env: {}, execPath: '/opt/starfire/starfire', isThere: () => true }), '/opt/starfire/starfire');
  assert.equal(programPath({ env: { APPIMAGE: '/home/me/starfire.AppImage' }, execPath: REAL, isThere }), '/home/me/starfire.AppImage');
});

test('an entry of an older version that skips the launcher is repaired at the next start', { skip: process.platform !== 'linux' }, async (t) => {
  const folder = scratchFolder(t);
  const launcher = path.join(folder, 'starfire');
  const entry = path.join(folder, 'autostart', 'starfire-desktop.desktop');
  fs.mkdirSync(path.dirname(entry));
  fs.writeFileSync(entry, autostartEntry({ execPath: `${launcher}.bin` }));
  fs.writeFileSync(launcher, '');
  const { APPIMAGE, ...env } = process.env;
  t.mock.property(process, 'env', { ...env, XDG_CONFIG_HOME: folder });
  t.mock.property(process, 'execPath', `${launcher}.bin`);
  await startDesktop(t, { userData: folder, settings: { startWithSystem: true } });
  assert.ok(fs.readFileSync(entry, 'utf8').split('\n').includes(`Exec="${launcher}" ${HIDDEN_FLAG}`));
});
