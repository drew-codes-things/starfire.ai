const test = require('node:test');
const assert = require('node:assert/strict');
const { getEventListeners } = require('node:events');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { createVoiceParts, partsFor } = require('../src/voiceParts');
const { execFileSync } = require('node:child_process');
const { Readable } = require('node:stream');
const { setTimeout: delay } = require('node:timers/promises');
const { Worker } = require('node:worker_threads');
const zlib = require('node:zlib');
const { unpackTar } = require('../src/tarReader');
const { entryFor, sha256Of, tarball } = require('./fixtures/tarball');
const { scratchFolder, until } = require('./fixtures/artyRig');
const { allEnded, areFilesUnchanged, describeFiles } = require('../src/partsCheck');

const PROGRAM = { name: 'bin/arty', content: 'made up program', mode: 0o755 };
const PLENTY = async () => 1e12;

async function serve(t, archive, { cutAt = null, ignoresRange = false } = {}) {
  const asked = [];
  const settings = { cutAt, ignoresRange, status: null };
  const server = http.createServer((request, response) => {
    const range = request.headers.range;
    asked.push(range || 'all');
    if (settings.status) {
      response.writeHead(settings.status).end();
      return;
    }
    const from = range && !settings.ignoresRange ? Number(range.match(/bytes=(\d+)-/)[1]) : 0;
    const rest = archive.subarray(from);
    response.writeHead(from > 0 ? 206 : 200, { 'Content-Length': rest.length, ...(from > 0 ? { 'Content-Range': `bytes ${from}-${archive.length - 1}/${archive.length}` } : {}) });
    if (settings.cutAt === null) response.end(rest);
    else response.write(rest.subarray(0, settings.cutAt), () => until(() => settings.hasTaken(settings.cutAt), 'the client has what was sent').then(() => response.destroy()));
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  t.after(() => { server.closeAllConnections(); server.close(); });
  return { url: `http://127.0.0.1:${server.address().port}/parts.tar.gz`, asked, settings };
}

function hasTakenInto(partial) {
  return (bytes) => fs.existsSync(partial) && fs.statSync(partial).size === bytes;
}

async function build(t, entries, { more = {}, server = {}, options = {}, archive = tarball(entries) } = {}) {
  const place = scratchFolder(t);
  const folder = path.join(place, 'arty-parts');
  const served = await serve(t, archive, server);
  const parts = entryFor(archive, served.url, more);
  served.settings.hasTaken = hasTakenInto(path.join(folder, `${parts.sha256}.part`));
  const files = createVoiceParts({ folder, parts, freeBytes: PLENTY, isAllowedUrl: () => true, ...options });
  const install = (signal = new AbortController().signal, onProgress = () => {}) => files.install({ signal, onProgress });
  return { place, folder, files, parts, install, archive, ...served };
}

function everythingIn(folder) {
  return fs.readdirSync(folder, { recursive: true }).map((name) => name.split(path.sep).join('/')).sort();
}

test('the list that ships with the app is valid and holds no voice parts yet', () => {
  const shipped = require('../src/voiceParts.json');
  assert.equal(shipped.version, 1);
  for (const system of ['linux-x64', 'win32-x64', 'darwin-x64', 'darwin-arm64']) assert.equal(partsFor(shipped, system), null);
});

test('an entry needs an https address, a size, a full SHA-256 and a program inside the folder', () => {
  const good = { url: 'https://example.org/a.tar.gz', bytes: 5, sha256: 'a'.repeat(64), unpackedBytes: 9, program: 'bin/arty', programSha256: 'b'.repeat(64) };
  const list = (entry) => ({ version: 1, systems: { here: entry } });
  assert.deepEqual(partsFor(list(good), 'here'), { ...good, args: [] });
  assert.equal(partsFor(list(good), 'constructor'), null);
  const bad = [{ url: 'http://example.org/a' }, { url: 'file:///etc/passwd' }, { url: undefined }, { bytes: 0 }, { bytes: '5' }, { sha256: 'abc' }, { sha256: undefined },
    { unpackedBytes: -1 }, { program: '../arty' }, { program: '/bin/sh' }, { program: undefined }, { programSha256: undefined }, { programSha256: 'abc' }, { args: 'x' }, { args: [1] }];
  for (const change of bad) assert.throws(() => partsFor(list({ ...good, ...change }), 'here'), /not valid/, JSON.stringify(change));
});

test('a whole archive is fetched, checked, unpacked and recorded, and the download is gone', async (t) => {
  const rig = await build(t, [{ name: './', kind: '5' }, { name: 'bin/', kind: '5', mode: 0o755 }, PROGRAM, { name: 'lib/deep/note.txt', content: 'x'.repeat(1500) }]);
  const steps = [];
  assert.equal(rig.files.isInstalled(), false);
  await rig.install(undefined, ({ step }) => steps.push(step));
  assert.equal(rig.files.isInstalled(), true);
  assert.deepEqual([...new Set(steps)], ['download', 'check', 'unpack']);
  assert.deepEqual(everythingIn(rig.folder), ['installed', 'installed.json', 'installed/bin', 'installed/bin/arty', 'installed/lib', 'installed/lib/deep', 'installed/lib/deep/note.txt']);
  const { program, cwd } = rig.files.command();
  assert.equal(fs.readFileSync(program, 'utf8'), PROGRAM.content);
  assert.equal(fs.readFileSync(path.join(cwd, 'lib/deep/note.txt'), 'utf8').length, 1500);
  if (process.platform !== 'win32') assert.equal(fs.statSync(program).mode & 0o777, 0o755);
});

test('a download that was cut goes on where it stopped', async (t) => {
  const rig = await build(t, [PROGRAM], { server: { cutAt: 60 } });
  await assert.rejects(rig.install());
  assert.equal(rig.files.hasStartedDownload(), true);
  assert.equal(rig.files.isInstalled(), false);
  rig.settings.cutAt = null;
  await rig.install();
  assert.deepEqual(rig.asked, ['all', 'bytes=60-']);
  assert.equal(rig.files.isInstalled(), true);
});

test('a server that cannot go on from the middle sends the whole file again', async (t) => {
  const rig = await build(t, [PROGRAM], { server: { cutAt: 60 } });
  await assert.rejects(rig.install());
  Object.assign(rig.settings, { cutAt: null, ignoresRange: true });
  await rig.install();
  assert.equal(rig.files.isInstalled(), true);
});

test('stopping keeps what was fetched and unpacks nothing', async (t) => {
  const rig = await build(t, [PROGRAM]);
  const stopper = new AbortController();
  await assert.rejects(rig.install(stopper.signal, ({ step }) => { if (step === 'check') stopper.abort(); }));
  assert.equal(rig.files.isInstalled(), false);
  assert.deepEqual(everythingIn(rig.folder), [`${rig.parts.sha256}.part`]);
  await rig.install();
  assert.deepEqual(rig.asked, ['all']);
});

test('a file with another SHA-256 is deleted before anything is unpacked', async (t) => {
  const rig = await build(t, [PROGRAM], { more: { sha256: 'b'.repeat(64) } });
  const steps = [];
  await assert.rejects(rig.install(undefined, ({ step }) => steps.push(step)), /not the file it should be/);
  assert.equal(steps.includes('unpack'), false);
  assert.deepEqual(everythingIn(rig.folder), []);
});

test('a file larger than the list says is deleted, a shorter one is kept to go on', async (t) => {
  const archive = tarball([PROGRAM]);
  const larger = await build(t, [], { archive, more: { bytes: archive.length - 1 } });
  await assert.rejects(larger.install(), /not the file it should be/);
  assert.deepEqual(everythingIn(larger.folder), []);
  const shorter = await build(t, [], { archive, more: { bytes: archive.length + 1 } });
  await assert.rejects(shorter.install(), /ended too early/);
  assert.equal(shorter.files.hasStartedDownload(), true);
});

test('too little free space is said before anything is asked of the server', async (t) => {
  const rig = await build(t, [PROGRAM], { options: { freeBytes: async () => 150e6 } });
  await assert.rejects(rig.install(), /not enough free space: 201 MB is needed and 150 MB is free/);
  assert.deepEqual(rig.asked, []);
});

test('a server that answers with an error, or stops sending, is reported', async (t) => {
  const failing = await build(t, [PROGRAM]);
  failing.settings.status = 503;
  await assert.rejects(failing.install(), /answered 503/);
  const never = () => new Promise(() => {});
  const stalled = await build(t, [PROGRAM], { options: { stallMs: 30, fetchImpl: (url, { signal }) => Promise.race([never(), new Promise((resolve, reject) => { signal.addEventListener('abort', () => reject(signal.reason)); })]) } });
  await assert.rejects(stalled.install(), /stopped moving/);
});

test('a download sent on to an address that is not https is refused', async (t) => {
  const rig = await build(t, [PROGRAM], { options: { isAllowedUrl: undefined } });
  await assert.rejects(rig.install(), /not https/);
});

const BAD_ARCHIVES = {
  'a parent folder': [{ name: '../outside', content: 'x' }],
  'a parent folder in the middle': [{ name: 'bin/../../outside', content: 'x' }],
  'an absolute path': [{ name: '/tmp/outside', content: 'x' }],
  'a Windows path': [{ name: 'bin\\..\\..\\outside', content: 'x' }],
  'a Windows drive': [{ name: 'C:outside', content: 'x' }],
  'a Windows device': [{ name: 'bin/NUL.txt', content: 'x' }],
  'a name that ends in a dot': [{ name: 'bin./x', content: 'x' }],
  'a symbolic link': [{ name: 'bin/link', kind: '2', linkName: '/etc' }],
  'a hard link': [{ name: 'bin/link', kind: '1', linkName: 'bin/arty' }],
  'a device': [{ name: 'bin/device', kind: '3' }],
  'a long-name extension': [{ name: 'x', kind: 'x', content: 'y' }],
  'the same file twice': [PROGRAM],
  'more bytes than announced': [{ name: 'big', content: 'x'.repeat(100001) }],
};

for (const [what, entries] of Object.entries(BAD_ARCHIVES)) {
  test(`an archive with ${what} is refused and leaves nothing unpacked`, async (t) => {
    const rig = await build(t, [PROGRAM, ...entries]);
    await assert.rejects(rig.install());
    assert.equal(rig.files.isInstalled(), false);
    assert.deepEqual(everythingIn(rig.folder), [`${rig.parts.sha256}.part`]);
    assert.deepEqual(fs.readdirSync(rig.place), ['arty-parts']);
  });
}

test('an archive that is cut short, damaged or without its program is refused', async (t) => {
  const cut = await build(t, [], { archive: tarball([PROGRAM], { hasEnd: false }) });
  await assert.rejects(cut.install(), /cut short/);
  const damaged = await build(t, [], { archive: tarball([{ ...PROGRAM, size: 'made up program'.length }, { name: 'x', content: 'y'.repeat(600), size: 5 }]) });
  await assert.rejects(damaged.install());
  const empty = await build(t, [{ name: 'readme', content: 'x' }]);
  await assert.rejects(empty.install(), /no program/);
});

test('a program that was changed after it was installed is not started and has to be fetched again', async (t) => {
  const rig = await build(t, [PROGRAM]);
  await rig.install();
  assert.deepEqual(await rig.files.checkedCommand(), rig.files.command());
  fs.writeFileSync(rig.files.command().program, 'made up progrem');
  await assert.rejects(rig.files.checkedCommand(), /changed after it was installed/);
  assert.equal(rig.files.isInstalled(), false);
  await rig.install();
  assert.deepEqual(await rig.files.checkedCommand(), rig.files.command());
});

const SCRIPT = { name: 'server/parts.py', content: 'print("one")' };
const LIBRARY = { name: 'lib/voice.so', content: 'library one' };
const OTHERS = [{ name: 'server/other.py', content: 'print("six")' }, { name: 'lib/other.so', content: 'library six' }];
const CHECKS = { 'every file by its checksum': undefined, 'libraries by size and time': 0 };

function changeInPlace(file, content) {
  const { atime, mtime } = fs.statSync(file);
  fs.writeFileSync(file, content);
  fs.utimesSync(file, atime, mtime);
}

function changePlaces(one, other) {
  fs.renameSync(one, `${one}.was`);
  fs.renameSync(other, one);
  fs.renameSync(`${one}.was`, other);
}

const CHANGES = {
  'a changed script': (at) => changeInPlace(at('server/parts.py'), 'print("two")'),
  'a changed library': (at) => changeInPlace(at('lib/voice.so'), 'library two'),
  'a changed program': (at) => changeInPlace(at('bin/arty'), 'made up progrem'),
  'two scripts that changed places': (at) => changePlaces(at('server/parts.py'), at('server/other.py')),
  'two libraries that changed places': (at) => changePlaces(at('lib/voice.so'), at('lib/other.so')),
  'a library of another size': (at) => fs.appendFileSync(at('lib/voice.so'), 'x'),
  'a script beside the others': (at) => fs.writeFileSync(at('server/json.py'), ''),
  'a script in a new folder': (at) => { fs.mkdirSync(at('server/json')); fs.writeFileSync(at('server/json/__init__.py'), ''); },
  'a file that is gone': (at) => fs.rmSync(at('lib/voice.so')),
  'no list of files': (at, rig) => fs.rmSync(`${rig.folder}.files.json`),
};

for (const [how, fullCheckBytes] of Object.entries(CHECKS)) {
  for (const [what, change] of Object.entries(CHANGES)) {
    test(`with ${how}, ${what} is found before the start`, async (t) => {
      const rig = await build(t, [PROGRAM, SCRIPT, LIBRARY, ...OTHERS], { options: { fullCheckBytes } });
      await rig.install();
      assert.deepEqual(await rig.files.checkedCommand(), rig.files.command());
      change((name) => path.join(rig.files.command().cwd, name), rig);
      await assert.rejects(rig.files.checkedCommand(), /changed after it was installed/);
      assert.equal(rig.files.isInstalled(), false);
      await rig.install();
      assert.deepEqual(await rig.files.checkedCommand(), rig.files.command());
    });
  }

  test(`with ${how}, another time alone is no change, and a link in the parts is one`, { skip: process.platform === 'win32' }, async (t) => {
    const rig = await build(t, [PROGRAM, SCRIPT, LIBRARY], { options: { fullCheckBytes } });
    await rig.install();
    const library = path.join(rig.files.command().cwd, 'lib/voice.so');
    fs.utimesSync(library, 1, 1);
    assert.deepEqual(await rig.files.checkedCommand(), rig.files.command());
    fs.renameSync(path.dirname(library), path.join(rig.place, 'lib'));
    fs.symlinkSync(path.join(rig.place, 'lib'), path.dirname(library));
    await assert.rejects(rig.files.checkedCommand(), /changed after it was installed/);
  });
}

test('a changed program is found although the list of files was changed with it', async (t) => {
  const rig = await build(t, [PROGRAM]);
  await rig.install();
  const { program, cwd } = rig.files.command();
  fs.writeFileSync(program, 'made up progrem');
  const files = await describeFiles(cwd, { [PROGRAM.name]: sha256Of('made up progrem') });
  fs.writeFileSync(`${rig.folder}.files.json`, JSON.stringify({ sha256: rig.parts.sha256, files }));
  await assert.rejects(rig.files.checkedCommand(), /changed after it was installed/);
});

for (const [how, fullCheckBytes] of Object.entries(CHECKS)) {
  test(`with ${how}, a link to the same content in place of a file is found before the start`, { skip: process.platform === 'win32' }, async (t) => {
    for (const { name } of [PROGRAM, SCRIPT, LIBRARY]) {
      const rig = await build(t, [PROGRAM, SCRIPT, LIBRARY], { options: { fullCheckBytes } });
      await rig.install();
      const file = path.join(rig.files.command().cwd, name);
      fs.renameSync(file, path.join(rig.place, 'copy'));
      fs.symlinkSync(path.join(rig.place, 'copy'), file);
      await assert.rejects(rig.files.checkedCommand(), /changed after it was installed/, name);
    }
  });
}

test('a file larger than the piece that is read at once is read to its end', async (t) => {
  const folder = scratchFolder(t);
  const content = 'x'.repeat(2.5 * 1024 * 1024);
  fs.writeFileSync(path.join(folder, 'voice.so'), content);
  const check = async (known) => areFilesUnchanged(folder, await describeFiles(folder, { 'voice.so': sha256Of(known) }), { program: 'voice.so' });
  assert.equal(await check(content), true);
  assert.equal(await check(`${content.slice(0, -1)}y`), false);
});

function onNextReader(t, work) {
  process.once('worker', work);
  t.after(() => process.off('worker', work));
}

test('a stop ends the check and a reader that is not done, and the parts stay installed', { timeout: 20000 }, async (t) => {
  const rig = await build(t, [PROGRAM, SCRIPT, LIBRARY]);
  await rig.install();
  const stopper = new AbortController();
  let reader = null;
  t.after(() => reader?.terminate());
  const withoutWork = t.mock.method(Worker.prototype, 'postMessage', () => {});
  onNextReader(t, (started) => {
    reader = started;
    stopper.abort(new Error('switched off'));
  });
  await assert.rejects(rig.files.checkedCommand(stopper.signal), /switched off/);
  assert.equal(reader.threadId, -1);
  withoutWork.mock.restore();
  assert.equal(rig.files.isInstalled(), true);
  await assert.rejects(rig.files.checkedCommand(stopper.signal), /switched off/);
  assert.deepEqual(await rig.files.checkedCommand(), rig.files.command());
});

function readersThatEndOneByOne(t) {
  const readers = [];
  const note = (reader) => readers.push(reader);
  process.on('worker', note);
  t.after(() => process.off('worker', note));
  const end = Worker.prototype.terminate;
  t.mock.method(Worker.prototype, 'postMessage', () => {});
  t.mock.method(Worker.prototype, 'terminate', async function endInTurn() {
    await delay(readers.indexOf(this) * 50);
    return end.call(this);
  });
  return readers;
}

async function stopWithReaders(readers, count, check) {
  const stopper = new AbortController();
  const checking = assert.rejects(check(stopper.signal), /switched off/);
  await until(() => readers.length === count, 'all readers were started');
  stopper.abort(new Error('switched off'));
  await checking;
  assert.deepEqual(readers.map(({ threadId }) => threadId), readers.map(() => -1));
}

test('a stopped check of many files ends only when every reader is gone', { timeout: 20000 }, async (t) => {
  const folder = scratchFolder(t);
  const names = Array.from({ length: 150 }, (unused, index) => `part${index}.py`);
  names.forEach((name) => fs.writeFileSync(path.join(folder, name), name));
  const files = await describeFiles(folder, Object.fromEntries(names.map((name) => [name, sha256Of(name)])));
  await stopWithReaders(readersThatEndOneByOne(t), 3, (signal) => areFilesUnchanged(folder, files, { signal }));
});

test('a reader that hangs on a blocked file holds a stop up for a moment only', { timeout: 20000 }, async () => {
  const blocked = new Promise(() => {});
  const startedAt = Date.now();
  await assert.rejects(allEnded([blocked, Promise.reject(new Error('switched off'))], 100), /switched off/);
  assert.ok(Date.now() - startedAt < 2000);
});

const LIMIT_NOTICED_MS = 5000;

function readersThatHang(t) {
  const readers = [];
  const askedToEnd = [];
  const note = (reader) => readers.push(reader);
  process.on('worker', note);
  const { terminate } = Worker.prototype;
  const mocks = [
    t.mock.method(Worker.prototype, 'postMessage', () => {}),
    t.mock.method(Worker.prototype, 'terminate', function neverEnd() { askedToEnd.push(this); return new Promise(() => {}); }),
  ];
  const letGo = () => { process.off('worker', note); mocks.forEach(({ mock }) => mock.restore()); };
  t.after(() => { letGo(); return Promise.all(readers.map((reader) => terminate.call(reader))); });
  return { readers, askedToEnd, letGo };
}

for (const [what, endCheck, told] of [
  ['Stop is pressed', ({ stopper }) => stopper.abort(), /^Error: The check of the voice parts was stopped\.$/],
  ['one reader fails', ({ readers }) => readers[0].emit('error', new Error('a reader broke')), /a reader broke/],
]) {
  test(`when every reader hangs and ${what}, the check ends after a moment and a new one starts clean`, { timeout: 20000 }, async (t) => {
    const rig = await buildWithModels(t);
    await rig.install();
    const { readers, askedToEnd, letGo } = readersThatHang(t);
    const stopper = new AbortController();
    const checking = assert.rejects(rig.files.checkedCommand(stopper.signal), told);
    await until(() => readers.length === 2, 'the program and the models are read');
    const endedAt = Date.now();
    endCheck({ stopper, readers });
    assert.deepEqual(new Set(askedToEnd), new Set(readers));
    await Promise.race([checking, delay(LIMIT_NOTICED_MS, undefined, { ref: false }).then(() => assert.fail('the check goes on'))]);
    assert.ok(Date.now() - endedAt < LIMIT_NOTICED_MS);
    letGo();
    for (const reader of [...readers]) {
      reader.emit('message', ['bin/arty']);
      reader.emit('error', new Error('too late'));
    }
    assert.deepEqual(await rig.files.checkedCommand(new AbortController().signal), rig.files.command());
    assert.equal(rig.files.isInstalled(), true);
  });
}

test('when the folder of the program cannot be listed, a hanging reader of the models is ended too', { timeout: 20000 }, async (t) => {
  const rig = await buildWithModels(t);
  await rig.install();
  const { readers, askedToEnd } = readersThatHang(t);
  t.mock.method(fs.promises, 'readdir', async () => {
    await until(() => readers.length === 1, 'the models are read');
    throw new Error('EIO: made up');
  });
  await assert.rejects(rig.files.checkedCommand(), /EIO: made up/);
  assert.deepEqual(askedToEnd, readers);
});

test('once the others have ended too, nothing of the limit holds the app up', () => {
  const script = `require(${JSON.stringify(require.resolve('../src/partsCheck'))}).allEnded([Promise.reject(new Error('switched off')), Promise.resolve()], 60000).catch((error) => console.log(error.message))`;
  assert.equal(execFileSync(process.execPath, ['-e', script], { encoding: 'utf8', timeout: 20000, windowsHide: true }).trim(), 'switched off');
});

test('of two failures the first one is told', async () => {
  const late = delay(30).then(() => { throw new Error('the later one'); });
  await assert.rejects(allEnded([late, Promise.reject(new Error('the first one'))]), /the first one/);
});

test('works that all end give their results in order', async () => {
  assert.deepEqual(await allEnded([delay(20, 'slow'), Promise.resolve('quick')]), ['slow', 'quick']);
});

test('a good check leaves nothing waiting for a later stop', async (t) => {
  const rig = await build(t, [PROGRAM]);
  await rig.install();
  const { signal } = new AbortController();
  assert.deepEqual(await rig.files.checkedCommand(signal), rig.files.command());
  assert.equal(getEventListeners(signal, 'abort').length, 0);
});

test('a stopped check ends only when the readers of the program and of the models are gone', { timeout: 20000 }, async (t) => {
  const rig = await buildWithModels(t);
  await rig.install();
  await stopWithReaders(readersThatEndOneByOne(t), 2, rig.files.checkedCommand);
});

test('a reader that ends before its work is done does not count as a passed check', async (t) => {
  const rig = await build(t, [PROGRAM, SCRIPT, LIBRARY]);
  await rig.install();
  onNextReader(t, (reader) => reader.terminate());
  await assert.rejects(rig.files.checkedCommand(), /ended too early/);
  assert.equal(rig.files.isInstalled(), true);
});

function readsDuringCheck(rig) {
  const log = path.join(rig.place, 'reads');
  const script = `require(${JSON.stringify(require.resolve('../src/voiceParts'))}).createVoiceParts(${JSON.stringify({ folder: rig.folder, parts: rig.parts, fullCheckBytes: 0 })}).checkedCommand()`;
  execFileSync(process.execPath, ['--require', path.join(__dirname, 'fixtures', 'countReads.js'), '-e', script], { env: { ...process.env, READS_LOG: log } });
  const installed = `${rig.files.command().cwd}${path.sep}`;
  return fs.readFileSync(log, 'utf8').split('\n').filter(Boolean).map((line) => JSON.parse(line)).filter(({ file }) => file.startsWith(installed))
    .map((read) => ({ ...read, file: read.file.slice(installed.length).split(path.sep).join('/') }));
}

test('a check opens the program and each script once, reads each in one go off the main thread, and opens no known library', async (t) => {
  const scripts = Array.from({ length: 200 }, (unused, index) => ({ name: `server/part${index}.py`, content: `print(${index})` }));
  const rig = await build(t, [PROGRAM, LIBRARY, ...scripts]);
  await rig.install();
  const reads = readsDuringCheck(rig);
  assert.deepEqual(reads.map(({ file }) => file).sort(), [PROGRAM, ...scripts].map(({ name }) => name).sort());
  assert.deepEqual(reads.filter(({ times, isMainThread }) => times !== 1 || isMainThread), []);
});

test('the program and a script are read again although their size and times are the known ones, a library is not', async (t) => {
  const folder = scratchFolder(t);
  for (const [name, isUnchanged] of [['arty', false], ['parts.py', false], ['voice.so', true]]) {
    fs.writeFileSync(path.join(folder, name), 'print("two")');
    const files = await describeFiles(folder, { [name]: sha256Of('print("one")') });
    assert.equal(await areFilesUnchanged(folder, files, { program: 'arty', fullCheckBytes: 0 }), isUnchanged, name);
    fs.rmSync(path.join(folder, name));
  }
});

const modeOf = (folder) => fs.statSync(folder).mode & 0o777;

test('the folder of the parts is for this user only, also one that was open to others', { skip: process.platform === 'win32' }, async (t) => {
  const made = await build(t, [PROGRAM]);
  await made.install();
  assert.equal(modeOf(made.folder), 0o700);
  fs.chmodSync(made.folder, 0o777);
  await made.files.checkedCommand();
  assert.equal(modeOf(made.folder), 0o700);
  const found = await build(t, [PROGRAM]);
  fs.mkdirSync(found.folder);
  fs.chmodSync(found.folder, 0o755);
  await found.install();
  assert.equal(modeOf(found.folder), 0o700);
});

test('a folder of the parts that belongs to somebody else is refused', { skip: process.platform === 'win32' }, async (t) => {
  const rig = await build(t, [PROGRAM]);
  await rig.install();
  const mine = process.getuid();
  t.mock.method(process, 'getuid', () => mine + 1);
  await assert.rejects(rig.files.checkedCommand(), /belongs to another user/);
  await assert.rejects(rig.install(), /belongs to another user/);
});

test('a link in place of the program is not followed', { skip: process.platform === 'win32' }, async (t) => {
  const rig = await build(t, [PROGRAM]);
  await rig.install();
  const { program } = rig.files.command();
  fs.renameSync(program, path.join(rig.place, 'copy'));
  fs.symlinkSync(path.join(rig.place, 'copy'), program);
  await assert.rejects(rig.files.checkedCommand(), /changed after it was installed/);
});

test('an archive whose program is not the one in the list is refused', async (t) => {
  const rig = await build(t, [PROGRAM], { more: { programSha256: 'b'.repeat(64) } });
  await assert.rejects(rig.install(), /not the one/);
  assert.equal(rig.files.isInstalled(), false);
});

test('an archive of many empty files, folders or bare headers is refused by their number', async (t) => {
  const manyOf = (entryAt) => Array.from({ length: 6 }, (unused, index) => entryAt(index));
  const kinds = [(index) => ({ name: `empty${index}` }), (index) => ({ name: `folder${index}/`, kind: '5' }), () => ({ name: './', kind: '5' })];
  for (const entryAt of kinds) {
    const unpack = (maxEntries) => unpackTar(Readable.from([zlib.gunzipSync(tarball(manyOf(entryAt)))]), { folder: scratchFolder(t), maxBytes: 100, maxEntries });
    await unpack(6);
    await assert.rejects(unpack(5), /more files than/);
  }
});

test('files for another version are not taken for this one and are replaced whole', async (t) => {
  const rig = await build(t, [PROGRAM]);
  fs.mkdirSync(path.join(rig.folder, 'installed', 'bin'), { recursive: true });
  fs.writeFileSync(path.join(rig.folder, 'installed', 'bin', 'old'), 'old');
  fs.writeFileSync(path.join(rig.folder, 'installed.json'), JSON.stringify({ sha256: 'c'.repeat(64) }));
  assert.equal(rig.files.isInstalled(), false);
  await rig.install();
  assert.equal(rig.files.isInstalled(), true);
  assert.deepEqual(fs.readdirSync(path.join(rig.folder, 'installed', 'bin')), ['arty']);
});

test('remove deletes its own folder and nothing a link in it points at', { skip: process.platform === 'win32' }, async (t) => {
  const rig = await build(t, [PROGRAM]);
  await rig.install();
  const kept = path.join(rig.place, 'config.json');
  fs.writeFileSync(kept, 'mine');
  fs.mkdirSync(path.join(rig.place, 'other'));
  fs.writeFileSync(path.join(rig.place, 'other', 'file'), 'mine');
  fs.symlinkSync(path.join(rig.place, 'other'), path.join(rig.folder, 'installed', 'way-out'));
  await rig.files.remove();
  assert.deepEqual(everythingIn(rig.place), ['config.json', 'other', 'other/file']);
});

test('a link in place of the folder is not written through, and removing it leaves its target', { skip: process.platform === 'win32' }, async (t) => {
  const rig = await build(t, [PROGRAM]);
  const other = path.join(rig.place, 'other');
  fs.mkdirSync(other);
  fs.symlinkSync(other, rig.folder);
  await assert.rejects(rig.install(), /not a plain folder/);
  fs.writeFileSync(path.join(other, 'file'), 'mine');
  await rig.files.remove();
  assert.deepEqual(everythingIn(rig.place), ['other', 'other/file']);
});

const MODELS = [{ path: 'models/voice/speak.onnx', content: 'm'.repeat(300) }, { path: 'models/hear.bin', content: 'h'.repeat(200) }];

async function buildWithModels(t, { change = () => ({}), ...rest } = {}) {
  const served = await Promise.all(MODELS.map(({ content }) => serve(t, Buffer.from(content))));
  const models = MODELS.map(({ path: place, content }, index) => ({ url: served[index].url, bytes: content.length, sha256: sha256Of(content), path: place, ...change(index) }));
  const rig = await build(t, [PROGRAM], { more: { models }, ...rest });
  models.forEach(({ sha256 }, index) => { served[index].settings.hasTaken = hasTakenInto(path.join(rig.folder, `${sha256}.part`)); });
  return { ...rig, models, served };
}

test('an entry may list models, each with its own https address, size, SHA-256 and place', () => {
  const entry = { url: 'https://example.org/a.tar.gz', bytes: 5, sha256: 'a'.repeat(64), unpackedBytes: 9, program: 'bin/arty', programSha256: 'b'.repeat(64) };
  const model = { url: 'https://example.org/m', bytes: 5, sha256: 'c'.repeat(64), path: 'models/voice/m.onnx' };
  const read = (models) => partsFor({ version: 1, systems: { here: { ...entry, models } } }, 'here');
  assert.deepEqual(read([model]).models, [model]);
  const twin = { ...model, sha256: 'd'.repeat(64) };
  const bad = [{}, 'x', [null], [{ ...model, url: 'http://example.org/m' }], [{ ...model, bytes: 0 }], [{ ...model, sha256: 'x' }], [{ ...model, path: 'models/../m' }], [{ ...model, path: '/models/m' }],
    [{ ...model, path: undefined }], [model, twin], [model, { ...twin, path: 'models/VOICE/M.onnx' }], [model, { ...twin, path: 'models/voice' }], [model, { ...model, path: 'models/other' }], [{ ...model, sha256: entry.sha256 }]];
  for (const models of bad) assert.throws(() => read(models), /not valid/, JSON.stringify(models));
});

test('the models are fetched with the archive, checked, and put under models', async (t) => {
  const rig = await buildWithModels(t);
  assert.deepEqual(rig.files.sizes(), { download: rig.parts.bytes + 500, unpacked: 100500 });
  const steps = [];
  await rig.install(undefined, (step) => steps.push(step));
  assert.equal(rig.files.isInstalled(), true);
  assert.deepEqual(everythingIn(rig.folder), ['installed', 'installed.json', 'installed/bin', 'installed/bin/arty', 'models', 'models/hear.bin', 'models/voice', 'models/voice/speak.onnx']);
  assert.equal(fs.readFileSync(path.join(rig.folder, 'models', 'voice', 'speak.onnx'), 'utf8'), MODELS[0].content);
  const downloads = steps.filter(({ step }) => step === 'download');
  assert.deepEqual([downloads.at(-1).done, downloads.at(-1).total], [rig.parts.bytes + 500, rig.parts.bytes + 500]);
  assert.deepEqual(await rig.files.checkedCommand(), rig.files.command());
});

test('a model that was cut goes on where it stopped, and until then nothing is installed', async (t) => {
  const rig = await buildWithModels(t);
  rig.served[1].settings.cutAt = 60;
  await assert.rejects(rig.install());
  assert.equal(rig.files.isInstalled(), false);
  assert.equal(rig.files.hasStartedDownload(), true);
  assert.equal(fs.existsSync(path.join(rig.folder, 'installed')), false);
  rig.served[1].settings.cutAt = null;
  await rig.install();
  assert.deepEqual([rig.asked, rig.served[0].asked, rig.served[1].asked], [['all'], ['all'], ['all', 'bytes=60-']]);
  assert.equal(rig.files.isInstalled(), true);
});

test('a model with another SHA-256 is deleted and nothing is installed', async (t) => {
  const rig = await buildWithModels(t, { change: (index) => (index === 1 ? { sha256: 'e'.repeat(64) } : {}) });
  await assert.rejects(rig.install(), /not the file it should be/);
  assert.equal(rig.files.isInstalled(), false);
  assert.equal(fs.existsSync(path.join(rig.folder, `${'e'.repeat(64)}.part`)), false);
  assert.equal(fs.existsSync(path.join(rig.folder, 'models')), false);
});

test('a model that is gone or cut short keeps Arty from starting, is named, and is the only thing fetched again', async (t) => {
  const rig = await buildWithModels(t);
  await rig.install();
  const place = path.join(rig.folder, 'models', 'voice', 'speak.onnx');
  for (const spoil of [() => fs.rmSync(place), () => fs.truncateSync(place, 10)]) {
    spoil();
    assert.equal(rig.files.isInstalled(), false);
    assert.match(rig.files.whatIsMissing(), /voice\/speak\.onnx/);
    await assert.rejects(rig.files.checkedCommand(), /voice\/speak\.onnx/);
    assert.equal(rig.files.sizes().download, 300);
    await rig.install();
    assert.equal(rig.files.isInstalled(), true);
  }
  assert.deepEqual([rig.asked.length, rig.served[0].asked.length, rig.served[1].asked.length], [1, 3, 1]);
});

test('a changed program is fetched again without its models', async (t) => {
  const rig = await buildWithModels(t);
  await rig.install();
  fs.writeFileSync(rig.files.command().program, 'made up progrem');
  await assert.rejects(rig.files.checkedCommand(), /changed after it was installed/);
  assert.equal(rig.files.isInstalled(), false);
  await rig.install();
  assert.deepEqual([rig.asked.length, rig.served[0].asked.length], [2, 1]);
  assert.equal(rig.files.isInstalled(), true);
});

test('a model that was changed and kept its size keeps Arty from starting, and is the only thing fetched again', async (t) => {
  for (const fullCheckBytes of [undefined, 1]) {
    const rig = await buildWithModels(t, { options: { fullCheckBytes } });
    await rig.install();
    await rig.files.checkedCommand();
    fs.writeFileSync(path.join(rig.folder, 'models', 'voice', 'speak.onnx'), 'x'.repeat(300));
    await assert.rejects(rig.files.checkedCommand(), /changed after it was installed/);
    assert.equal(rig.files.sizes().download, 300);
    await rig.install();
    await rig.files.checkedCommand();
    assert.deepEqual([rig.asked.length, rig.served[0].asked.length, rig.served[1].asked.length], [1, 2, 1]);
  }
});

test('a new list with other models of the same size replaces them and leaves no old one behind', async (t) => {
  const rig = await buildWithModels(t);
  await rig.install();
  const content = 'n'.repeat(300);
  const changed = { ...rig.models[0], url: (await serve(t, Buffer.from(content))).url, sha256: sha256Of(content) };
  const next = createVoiceParts({ folder: rig.folder, parts: { ...rig.parts, models: [changed] }, freeBytes: PLENTY, isAllowedUrl: () => true });
  assert.equal(next.isInstalled(), false);
  await next.install({ signal: new AbortController().signal });
  assert.equal(fs.readFileSync(path.join(rig.folder, 'models', 'voice', 'speak.onnx'), 'utf8'), content);
  assert.equal(fs.existsSync(path.join(rig.folder, 'models', 'hear.bin')), false);
});

test('the space for the models is asked for too', async (t) => {
  const rig = await buildWithModels(t, { change: () => ({ bytes: 40e6 }), options: { freeBytes: async () => 250e6 } });
  await assert.rejects(rig.install(), /281 MB is needed and 250 MB is free/);
});

test('a models folder that is a link is not written through', { skip: process.platform === 'win32' }, async (t) => {
  const rig = await buildWithModels(t);
  const other = path.join(rig.place, 'other');
  fs.mkdirSync(other);
  fs.mkdirSync(rig.folder);
  fs.symlinkSync(other, path.join(rig.folder, 'models'));
  await assert.rejects(rig.install(), /leads somewhere else/);
  assert.equal(rig.files.isInstalled(), false);
  assert.deepEqual(everythingIn(other).filter((name) => name.includes('.')), []);
});
