const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { createFolderGuard, folderProblem, isSecretName, commandNamesASecret } = require('../src/folderGuard');

function pickedFolder(t) {
  const base = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'starfire-guard-')));
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  const root = path.join(base, 'picked');
  fs.mkdirSync(path.join(root, 'src'), { recursive: true });
  fs.mkdirSync(path.join(base, 'picked-too'));
  fs.writeFileSync(path.join(root, 'src', 'a.txt'), 'a');
  fs.writeFileSync(path.join(base, 'outside.txt'), 'x');
  return { base, root };
}

function windowsFs(links = {}) {
  const known = new Map(Object.entries(links));
  const missing = () => Object.assign(new Error('missing'), { code: 'ENOENT' });
  return {
    realpathSync: { native: (target) => {
      const found = known.get(target.toLowerCase());
      if (!found) throw missing();
      return found;
    } },
    lstatSync: () => { throw missing(); },
  };
}

const WINDOWS_PLACES = { 'c:\\work\\app': 'C:\\Work\\App', 'c:\\work\\app\\src': 'C:\\Work\\App\\src', 'c:\\work\\app\\junction': 'D:\\Elsewhere', 'c:\\work': 'C:\\Work', 'c:\\': 'C:\\', 'd:\\': 'D:\\' };

function windowsGuard() {
  return createFolderGuard({ root: 'c:\\work\\app', platform: 'win32', fs: windowsFs(WINDOWS_PLACES) });
}

test('a file inside the picked folder is fine, whether it exists or not', (t) => {
  const guard = createFolderGuard({ root: pickedFolder(t).root });
  assert.equal(guard.check('src/a.txt').relative, 'src/a.txt');
  assert.equal(guard.check('src/new/deep.txt').relative, 'src/new/deep.txt');
  assert.equal(guard.check('.').relative, '.');
  assert.equal(guard.check(path.join(guard.root, 'src', 'a.txt')).relative, 'src/a.txt');
});

test('anything outside the picked folder is refused', (t) => {
  const { base, root } = pickedFolder(t);
  const guard = createFolderGuard({ root });
  for (const wanted of ['../outside.txt', 'src/../../outside.txt', path.join(base, 'outside.txt'), '/etc/passwd', '~/x', '~root/x', `${root}-too/x`, '..', '/']) {
    assert.equal(guard.check(wanted).ok, false, wanted);
  }
});

test('links that lead out are refused, also for files that do not exist yet', (t) => {
  const { base, root } = pickedFolder(t);
  fs.symlinkSync(base, path.join(root, 'up'));
  fs.symlinkSync(path.join(base, 'outside.txt'), path.join(root, 'file-link'));
  fs.symlinkSync(path.join(base, 'not-there.txt'), path.join(root, 'dangling'));
  fs.symlinkSync(path.join(root, 'loop'), path.join(root, 'loop'));
  const guard = createFolderGuard({ root });
  for (const wanted of ['up/outside.txt', 'up/new.txt', 'file-link', 'dangling', 'loop']) {
    assert.equal(guard.check(wanted).ok, false, wanted);
  }
});

test('a link to a secret file is refused under its innocent name, and so is an innocent target under a secret name', (t) => {
  const { root } = pickedFolder(t);
  fs.writeFileSync(path.join(root, '.env'), 'made up');
  fs.symlinkSync(path.join(root, '.env'), path.join(root, 'notes.txt'));
  fs.symlinkSync(path.join(root, 'src', 'a.txt'), path.join(root, 'server.pem'));
  const guard = createFolderGuard({ root });
  assert.equal(guard.check('notes.txt').reason, 'secret');
  assert.equal(guard.check('server.pem').reason, 'secret');
});

test('secret files are refused at any depth and in any letter case', (t) => {
  const guard = createFolderGuard({ root: pickedFolder(t).root });
  for (const wanted of ['.env', '.ENV', 'src/.env.local', 'prod.env', 'id_rsa', 'src/id_ed25519.pub', '.ssh/config', 'deploy.key', 'secrets.yaml', '.git-credentials', '.npmrc', 'a/.arty/settings.json', '\uff0eenv', '.env~', '.env-prod', '.env_backup', '.env2', '.env copy', '.env.swp', '#.env#', '.#.env', '.prod.env.swp', 'prod.env.bak', 'server.key.old~', '.npmrc.bak', '.envrc.sample', 'env', 'src/ENV', 'env.bak']) {
    assert.equal(guard.check(wanted).reason, 'secret', wanted);
  }
  for (const name of ['environment.js', 'keyboard.js', 'src', 'tokenizer.py', 'token.js', 'README.md', 'package.json', '.environment', '.envoy.yaml', 'notes.txt~', 'a.js.bak']) assert.equal(isSecretName(name), false, name);
});

test('a folder called env is an ordinary folder', (t) => {
  const { root } = pickedFolder(t);
  fs.mkdirSync(path.join(root, 'env'));
  const guard = createFolderGuard({ root });
  assert.equal(guard.check('env').ok, true);
  assert.equal(guard.check('env/a.py').ok, true);
});

test('paths that try to hide what they are get refused', (t) => {
  const guard = createFolderGuard({ root: pickedFolder(t).root });
  for (const wanted of ['', ' src', 'src ', 'a\u0000b', 'a\u202eb', '.env\u200b', 'a\nb', '"src/a.txt"', 'file:///etc/passwd', 'a'.repeat(5000), null, 7, {}]) {
    assert.equal(guard.check(wanted).ok, false, String(wanted).slice(0, 20));
  }
});

test('a list pattern stays inside the folder', (t) => {
  const guard = createFolderGuard({ root: pickedFolder(t).root });
  for (const fine of ['**/*', 'src/*.txt', '*.js', 'src/a.txt']) assert.equal(guard.checkPattern(fine).ok, true, fine);
  for (const bad of ['../*', '/etc/*', '~/*', 'src/**/../../*', 'C:/x/*', '', '.ssh/*']) assert.equal(guard.checkPattern(bad).ok, false, bad);
});

test('windows: inside paths work with either slash and any letter case', () => {
  const guard = windowsGuard();
  assert.equal(guard.root, 'C:\\Work\\App');
  assert.equal(guard.check('src\\a.txt').relative, 'src/a.txt');
  assert.equal(guard.check('src/a.txt').relative, 'src/a.txt');
  assert.equal(guard.check('c:\\WORK\\app\\src\\a.txt').ok, true);
});

test('windows: UNC, device, drive and stream tricks are refused', () => {
  const guard = windowsGuard();
  for (const wanted of [
    '\\\\server\\share\\x', '//server/share/x', '\\\\?\\C:\\Work\\App\\src', '\\\\.\\C:\\x', 'D:\\x', 'C:x', 'C:', 'D:src', '\\Windows\\x',
    'src\\a.txt:hidden', '.env::$DATA', 'src\\..\\..\\x', 'CON', 'src\\nul.txt', 'COM1', 'PROGRA~1\\x', 'src\\a.txt.', '.env ', 'src.\\a', '.env.',
    'junction\\x', 'C:\\Work\\Apple\\x',
  ]) {
    assert.equal(guard.check(wanted).ok, false, wanted);
  }
});

test('windows: on a real disk no spelling leaves the folder or reaches a secret', { skip: process.platform !== 'win32' }, (t) => {
  const { base, root } = pickedFolder(t);
  fs.writeFileSync(path.join(root, '.env'), 'KEY=made-up-value');
  fs.symlinkSync(base, path.join(root, 'up'), 'junction');
  fs.symlinkSync(root, path.join(base, 'alias'), 'junction');
  const guard = createFolderGuard({ root });
  assert.equal(guard.check(path.join(root, 'SRC', 'A.TXT').toUpperCase()).relative, 'src/a.txt');
  assert.equal(guard.check(path.join(base, 'alias', 'src', 'a.txt')).relative, 'src/a.txt');
  for (const wanted of [
    '.ENV', path.join(root, '.env').toUpperCase(), path.join(base, 'alias', '.env'), 'ENV~1', '.env::$DATA', 'src/a.txt:stream', '.env.', '.env \\', 'src \\a.txt',
    'NUL', 'src/con.txt', `\\\\?\\${root}\\.env`, `//?/${root}/src/a.txt`, `\\??\\${root}\\src\\a.txt`, '\\\\.\\nul', '\\\\localhost\\c$\\x',
    'up\\outside.txt', 'UP\\new.txt',
  ]) {
    assert.equal(guard.check(wanted).ok, false, wanted);
  }
});

test('the picked folder cannot be a drive, the home folder or a place that keeps keys', (t) => {
  const { base, root } = pickedFolder(t);
  const home = path.join(base, 'home');
  const kept = path.join(home, '.config', 'arty-cli');
  fs.mkdirSync(path.join(home, 'project'), { recursive: true });
  fs.mkdirSync(path.join(kept, 'inner'), { recursive: true });
  fs.mkdirSync(path.join(home, '.ssh'));
  const problem = (folder) => folderProblem({ folder, home, privateFolders: [kept] });
  assert.equal(problem(root), '');
  assert.equal(problem(path.join(home, 'project')), '');
  for (const folder of ['/', home, base, path.join(home, '.ssh'), kept, path.join(kept, 'inner'), path.join(home, '.config')]) {
    assert.notEqual(problem(folder), '', folder);
  }
});

test('windows: the picked folder cannot be a network share or a whole drive', () => {
  const problem = (folder) => folderProblem({ folder, home: 'C:\\Users\\me', platform: 'win32', fs: windowsFs(WINDOWS_PLACES) });
  assert.equal(problem('C:\\Work\\App'), '');
  for (const folder of ['\\\\server\\share', '\\\\?\\C:\\Work', 'C:\\', 'C:\\Users', 'c:\\users\\ME']) assert.notEqual(problem(folder), '', folder);
});

test('a command that names a secret file is noticed', () => {
  for (const command of ['cat .env', 'cat ./src/.env.local|head', "less 'id_rsa'", 'cp a/.env b', 'x=.env', 'cat <.env', 'type src\\.env']) {
    assert.equal(commandNamesASecret(command), true, command);
  }
  for (const command of ['npm test', 'node --test', 'git status', 'ls -la src', 'grep -rn token src', 'git commit -m "fix password reset"', 'node -p process.env']) assert.equal(commandNamesASecret(command), false, command);
});
