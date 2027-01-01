const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { findHelper, hasSavedAllowRules, helperEnvironment, helperSettingsFolder, helperSettingsProblem } = require('../src/helperProgram');

const RELAY = { url: 'http://127.0.0.1:5/v1', key: 'made-up-relay-key' };

function fakeFs(files) {
  const known = (file) => files.some((each) => each.toLowerCase() === file.toLowerCase());
  return {
    realpathSync: { native: (file) => { if (!known(file)) throw Object.assign(new Error('missing'), { code: 'ENOENT' }); return file; } },
    statSync: () => ({ isFile: () => true, size: 10 }),
    accessSync: () => {},
  };
}

test('windows: the installed program is found first, then full PATH folders, never a relative one or a .cmd', () => {
  const env = { LOCALAPPDATA: 'C:\\Users\\me\\AppData\\Local', Path: '.;tools;C:\\tools;C:\\work\\app\\bin' };
  const find = (files) => findHelper({ env, home: 'C:\\Users\\me', folder: 'C:\\work\\app', platform: 'win32', fs: fakeFs(files) });
  const installed = 'C:\\Users\\me\\AppData\\Local\\arty-cli\\venv\\Scripts\\arty-cli.exe';
  assert.equal(find([installed, 'C:\\tools\\arty-cli.exe']), installed);
  assert.equal(find(['C:\\tools\\arty-cli.exe']), 'C:\\tools\\arty-cli.exe');
  assert.equal(find(['C:\\tools\\arty-cli.cmd', 'C:\\work\\app\\bin\\arty-cli.exe', 'tools\\arty-cli.exe']), '');
});

test('windows: what pipx puts in the home folder is found without a PATH entry, after everything on PATH', () => {
  const pipx = 'C:\\Users\\me\\.local\\bin\\arty-cli.exe';
  const find = (files) => findHelper({ env: { Path: 'C:\\tools' }, home: 'C:\\Users\\me', folder: 'C:\\work', platform: 'win32', fs: fakeFs(files) });
  assert.equal(find([pipx]), pipx);
  assert.equal(find([pipx, 'C:\\tools\\arty-cli.exe']), 'C:\\tools\\arty-cli.exe');
});

test('windows: what pipx puts in the home folder is refused when it lies inside the picked folder', () => {
  const pipx = 'C:\\Users\\me\\.local\\bin\\arty-cli.exe';
  const find = (folder) => findHelper({ env: {}, home: 'C:\\Users\\me', folder, platform: 'win32', fs: fakeFs([pipx]) });
  for (const folder of ['C:\\Users\\me', 'C:\\Users\\me\\.local', 'c:\\users\\ME\\.local\\bin']) assert.equal(find(folder), '', folder);
});

test('windows: a home folder that is empty or not a full path gives no program', () => {
  for (const home of ['', '.', 'me', 'C:me']) {
    const pipx = path.win32.join(home, '.local', 'bin', 'arty-cli.exe');
    assert.equal(findHelper({ env: {}, home, folder: 'C:\\work', platform: 'win32', fs: fakeFs([pipx]) }), '', home);
  }
});

test('linux: a home install is found even when the desktop session has a short PATH', () => {
  const found = findHelper({ env: { PATH: '/usr/bin' }, home: '/home/me', folder: '/work', platform: 'linux', fs: fakeFs(['/home/me/.local/bin/arty-cli']) });
  assert.equal(found, '/home/me/.local/bin/arty-cli');
});

test('the environment is a short list, without the folder or the app image on PATH', () => {
  const env = { PATH: '/usr/bin:/work/bin:/tmp/.mount_x/usr/bin::rel', APPDIR: '/tmp/.mount_x', LC_ALL: 'C', LD_PRELOAD: 'x', PYTHONPATH: '/x', ARTY_CLI_BASE_URL: 'https://example.org', HOME: '/other', AWS_SECRET: 'made up' };
  const made = helperEnvironment({ env, home: '/home/me', folder: '/work', relay: RELAY, contextTokens: 0, platform: 'linux' });
  assert.equal(made.PATH, '/usr/bin:/home/me/.local/bin');
  assert.equal(made.HOME, '/home/me');
  for (const name of ['LD_PRELOAD', 'PYTHONPATH', 'ARTY_CLI_BASE_URL', 'AWS_SECRET', 'APPDIR', 'ARTY_CLI_CONTEXT_TOKENS']) assert.equal(made[name], undefined, name);
  assert.equal(made.ARTY_OUTSIDE_KEY, RELAY.key);
});

test('windows: names are matched in any letter case', () => {
  const made = helperEnvironment({ env: { SYSTEMROOT: 'C:\\Windows', Path: 'C:\\tools', Secret: 'x' }, home: 'C:\\Users\\me', folder: 'C:\\work', relay: RELAY, platform: 'win32' });
  assert.equal(made.SystemRoot, 'C:\\Windows');
  assert.equal(made.PATH, 'C:\\tools');
  assert.equal(made.Secret, undefined);
});

test('saved allow rules are noticed, and settings that cannot be read count as having some', () => {
  const has = (text) => hasSavedAllowRules({ settingsFolder: '/c', folder: '/work', platform: 'linux', fs: { readFileSync: (file) => {
    if (file !== '/c/settings.json' || text === undefined) throw Object.assign(new Error('missing'), { code: 'ENOENT' });
    return text;
  } } });
  for (const none of [undefined, '{}', '{"permissions": {"deny": ["run_command"], "rules": [{"tool": "x", "do": "ask"}]}}']) assert.equal(has(none), false, none);
  for (const some of ['{"permissions": {"allow": ["edit_file"]}}', '{"permissions": {"rules": [{"tool": "*", "do": "allow"}]}}', '{"hooks": {"PreToolUse": []}}', '{', '{"permissions": {"rules": 3}}']) assert.equal(has(some), true, some);
});

test('the settings folder follows the system, and settings that cannot be read stop the helper', () => {
  assert.equal(helperSettingsFolder({ env: { APPDATA: 'C:\\R' }, home: 'C:\\Users\\me', platform: 'win32' }), 'C:\\R\\arty-cli');
  assert.equal(helperSettingsFolder({ env: { XDG_CONFIG_HOME: '/c' }, home: '/home/me', platform: 'linux' }), '/c/arty-cli');
  const problem = (text) => helperSettingsProblem({ settingsFolder: '/c', platform: 'linux', fs: { statSync: () => ({ size: 10 }), readFileSync: () => text } });
  assert.equal(problem('{}'), '');
  assert.equal(problem('{"remote_servers": [{"name": "home"}]}'), '');
  assert.match(problem('{"remote_servers": [{"name": "outside"}]}'), /called "outside"/);
  assert.match(problem('{'), /could not be checked/);
  assert.match(problem('null'), /could not be checked/);
});
