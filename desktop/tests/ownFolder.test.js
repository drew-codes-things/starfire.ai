const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { Readable } = require('node:stream');
const zlib = require('node:zlib');
const { createArtyData } = require('../src/artyData');
const { createArtyKey } = require('../src/artyKey');
const { unpackTar } = require('../src/tarReader');
const { createVoiceParts } = require('../src/voiceParts');
const { entryFor, sha256Of, tarball } = require('./fixtures/tarball');
const { scratchFolder } = require('./fixtures/artyRig');

const skip = process.platform === 'win32';
const PROGRAM = { name: 'bin/arty', content: 'made up program', mode: 0o755 };
const MODEL = 'm'.repeat(300);
const OLD_MODEL = 'o'.repeat(300);

function build(t, { program = PROGRAM, model = MODEL, place = scratchFolder(t) } = {}) {
  const folder = path.join(place, 'arty-parts');
  const other = path.join(place, 'other');
  const archive = tarball([program, { name: 'lib/deep/note.txt', content: 'x' }]);
  const contents = { 'https://parts.example.com/a': archive, 'https://parts.example.com/m': Buffer.from(model) };
  const parts = {
    ...entryFor(archive, 'https://parts.example.com/a', { programSha256: sha256Of(program.content) }),
    models: [{ url: 'https://parts.example.com/m', bytes: model.length, sha256: sha256Of(model), path: 'models/voice/speak.onnx' }],
  };
  const hooks = { onFetch: () => {} };
  const fetchImpl = async (url) => { hooks.onFetch(url); return new Response(contents[url]); };
  const files = createVoiceParts({ folder, parts, fetchImpl, freeBytes: async () => 1e12 });
  const install = (onProgress = () => {}) => files.install({ signal: new AbortController().signal, onProgress });
  fs.mkdirSync(path.join(other, 'voice'), { recursive: true });
  fs.mkdirSync(path.join(other, 'bin'), { recursive: true });
  for (const name of ['mine', 'voice/mine', 'voice/speak.onnx', 'bin/arty']) fs.writeFileSync(path.join(other, name), `mine ${name}`);
  const before = contentOf(other);
  return { place, folder, other, files, parts, install, hooks, assertUntouched: () => assert.deepEqual(contentOf(other), before) };
}

function contentOf(folder) {
  return fs.readdirSync(folder, { recursive: true }).map(String).sort().map((name) => {
    const file = path.join(folder, name);
    return fs.statSync(file).isFile() ? [name, fs.readFileSync(file, 'utf8')] : [name];
  });
}

function turnIntoLink(place, target) {
  if (fs.existsSync(place)) fs.renameSync(place, `${place}.was`);
  fs.mkdirSync(path.dirname(place), { recursive: true });
  fs.symlinkSync(target, place);
}

const LINKED = {
  'the models': ['models', ''], 'a folder in the models': ['models/voice', 'voice'], 'a model': ['models/voice/speak.onnx', 'mine'], 'an extra folder of the models': ['models/extra', ''],
  'the installed program': ['installed', ''], 'a folder of the program': ['installed/bin', 'bin'], 'the folder to unpack in': ['unpacking', ''], 'the record': ['installed.json', 'mine'],
};

for (const [what, [name, target]] of Object.entries(LINKED)) {
  test(`an update touches nothing behind a link in place of ${what}`, { skip }, async (t) => {
    const old = build(t, { model: OLD_MODEL });
    await old.install();
    const { files, install, folder, other, assertUntouched } = build(t, { place: old.place, program: { ...PROGRAM, content: 'made up program 2' } });
    turnIntoLink(path.join(folder, name), path.join(other, target));
    await install().catch((error) => assert.match(error.message, /leads somewhere else/));
    assertUntouched();
    await files.remove();
    assertUntouched();
    assert.equal(fs.existsSync(folder), false);
  });
}

test('an update of the program alone deletes nothing in a models folder that was moved away and linked', { skip }, async (t) => {
  const old = build(t);
  await old.install();
  const moved = path.join(old.place, 'moved');
  fs.renameSync(path.join(old.folder, 'models'), moved);
  fs.writeFileSync(path.join(moved, 'mine'), 'mine');
  fs.symlinkSync(moved, path.join(old.folder, 'models'));
  const before = contentOf(moved);
  const { install } = build(t, { place: old.place, program: { ...PROGRAM, content: 'made up program 2' } });
  await assert.rejects(install(), /leads somewhere else/);
  assert.deepEqual(contentOf(moved), before);
});

test('the list of the files beside the folder is not written through a link, and removing it leaves the target alone', { skip }, async (t) => {
  const { files, folder, other, install, assertUntouched } = build(t);
  const list = `${folder}.files.json`;
  fs.symlinkSync(path.join(other, 'mine'), list);
  await install();
  assertUntouched();
  assert.equal(fs.lstatSync(list).isFile(), true);
  await files.checkedCommand();
  fs.rmSync(list);
  fs.symlinkSync(path.join(other, 'mine'), list);
  await files.remove();
  assertUntouched();
  assert.equal(fs.lstatSync(list, { throwIfNoEntry: false }), undefined);
});

for (const kind of ['symbolic', 'hard']) {
  test(`a started download that is a ${kind} link is not written through`, { skip }, async (t) => {
    const { folder, other, parts, install, assertUntouched } = build(t);
    fs.mkdirSync(folder);
    const link = kind === 'hard' ? fs.linkSync : fs.symlinkSync;
    link(path.join(other, 'mine'), path.join(folder, `${parts.sha256}.part`));
    await assert.rejects(install(), /leads somewhere else/);
    assertUntouched();
  });
}

test('a program is not started through a link in any part of its path', { skip }, async (t) => {
  for (const name of ['', 'installed', 'installed/bin', 'installed/bin/arty', 'models', 'models/voice']) {
    const { files, folder, install } = build(t);
    await install();
    assert.equal((await files.checkedCommand()).cwd, path.join(folder, 'installed'));
    const place = path.join(folder, name);
    turnIntoLink(place, `${place}.was`);
    await assert.rejects(files.checkedCommand(), undefined, name);
    assert.equal(files.isInstalled(), false, name);
  }
});

test('a folder that turns into a link while the parts are fetched and unpacked leads nowhere', { skip: process.platform !== 'linux' }, async (t) => {
  for (const [when, name, target] of [['fetch', '', ''], ['fetch', 'models', ''], ['unpack', '', ''], ['unpack', 'unpacking', ''], ['unpack', 'unpacking/bin', 'bin'], ['unpack', 'unpacking/lib', '']]) {
    const { folder, other, install, hooks, assertUntouched } = build(t);
    let isTurned = false;
    const turn = () => {
      if (isTurned) return;
      isTurned = true;
      turnIntoLink(path.join(folder, name), path.join(other, target));
    };
    if (when === 'fetch') hooks.onFetch = turn;
    await install(({ step }) => { if (step === when) turn(); }).catch(() => {});
    assert.equal(isTurned, true);
    assertUntouched();
  }
});

test('a folder that turns into a link while an old one is cleared leads nowhere', { skip: process.platform !== 'linux' }, async (t) => {
  const { folder, other, files, install, assertUntouched } = build(t);
  await install();
  const deep = path.join(folder, 'installed', 'lib');
  const fsPromises = require('node:fs/promises');
  const realReaddir = fsPromises.readdir;
  let isTurned = false;
  t.mock.method(fsPromises, 'readdir', async (...args) => {
    const found = await realReaddir(...args);
    if (!isTurned && found.some((entry) => (entry.name || entry) === 'lib')) {
      isTurned = true;
      turnIntoLink(deep, other);
    }
    return found;
  });
  await files.remove().catch(() => {});
  assert.equal(isTurned, true);
  assertUntouched();
});

test('an archive is not unpacked through a link that is already there', { skip }, async (t) => {
  const { other, place, assertUntouched } = build(t);
  const folder = path.join(place, 'target');
  fs.mkdirSync(folder);
  fs.symlinkSync(path.join(other, 'voice'), path.join(folder, 'bin'));
  for (const entry of [{ name: 'bin/new', content: 'x' }, { name: 'bin/deep/', kind: '5' }]) {
    await assert.rejects(unpackTar(Readable.from([zlib.gunzipSync(tarball([entry]))]), { folder, maxBytes: 100 }), /leads somewhere else/);
  }
  assertUntouched();
});

test('the data folder and the key are not changed or written through a link', { skip }, async (t) => {
  const { place, other, assertUntouched } = build(t);
  const folder = path.join(place, 'arty-data');
  fs.symlinkSync(other, folder);
  fs.chmodSync(other, 0o755);
  const data = createArtyData({ folder });
  await assert.rejects(data.prepare(), /not a plain folder/);
  assert.equal(fs.statSync(other).mode & 0o777, 0o755);
  await data.remove();
  assert.equal(data.exists(), false);
  const file = path.join(place, 'arty-key');
  const mine = path.join(other, 'mine');
  fs.symlinkSync(mine, `${file}.${process.pid}.tmp`);
  const key = createArtyKey({ file, platform: 'darwin', safeStorage: { isEncryptionAvailable: () => true, encryptString: (text) => Buffer.from(text), decryptString: String } });
  assert.deepEqual(key.store('made-up-key'), { ok: true });
  assert.equal(key.read(), 'made-up-key');
  assertUntouched();
});
