const nodeFs = require('node:fs');
const fs = require('node:fs/promises');
const path = require('node:path');
const { pipeline } = require('node:stream/promises');
const zlib = require('node:zlib');
const { clearFolder, closeToOthers, inFolder, isPlainPath, openToWrite, PRIVATE_FOLDER_MODE, removeOwn } = require('./ownFolder');
const { allEnded, areFilesUnchanged, changedModels, checksumOf, describeFiles, stopperFor } = require('./partsCheck');
const { safeSegments, unpackTar } = require('./tarReader');

const SHA256 = /^[0-9a-f]{64}$/;
const SPARE_BYTES = 200 * 1000 * 1000;
const STALL_MS = 60000;
const PRIVATE_FILE_MODE = 0o600;
const NO_PARTS = 'This version of starfire Desktop has no voice parts yet.';
const WAS_CHANGED = 'Arty was changed after it was installed, so it was not started. Press Try again to fetch the voice parts again.';
const RECORD = 'installed.json';
const MODELS_FOLDER = 'models';
const INSTALLED_FOLDER = 'installed';
const UNPACKING_FOLDER = 'unpacking';
const PARTIAL_CONTENT = 206;
const RANGE_NOT_SATISFIABLE = 416;

function isCount(value) {
  return Number.isSafeInteger(value) && value > 0;
}

function isDownloadUrl(value) {
  return typeof value === 'string' && URL.canParse(value) && new URL(value).protocol === 'https:';
}

function modelSegments(place) {
  const segments = typeof place === 'string' ? safeSegments(place) : null;
  return segments && segments[0] === MODELS_FOLDER && segments.length > 1 ? segments : null;
}

function isSoundModel(model, isAllowedUrl) {
  return model !== null && typeof model === 'object' && isAllowedUrl(model.url) && isCount(model.bytes) && SHA256.test(model.sha256)
    && modelSegments(model.path) !== null;
}

function haveOwnPlaces(models) {
  const places = models.map((model) => `${modelSegments(model.path).join('/').toLowerCase()}/`);
  return places.every((place, index) => places.every((other, otherIndex) => index === otherIndex || !other.startsWith(place)));
}

function areSoundModels(models, archiveSha256, isAllowedUrl) {
  if (!Array.isArray(models) || !models.every((model) => isSoundModel(model, isAllowedUrl))) return false;
  const checksums = new Set([archiveSha256, ...models.map((model) => model.sha256)]);
  return checksums.size === models.length + 1 && haveOwnPlaces(models);
}

function partsFor(manifest, system, { isAllowedUrl = isDownloadUrl } = {}) {
  const systems = manifest && manifest.version === 1 && manifest.systems ? manifest.systems : {};
  const entry = Object.hasOwn(systems, system) ? systems[system] : null;
  if (!entry) return null;
  const { args = [], models = [] } = entry;
  const isSound = isAllowedUrl(entry.url) && isCount(entry.bytes) && isCount(entry.unpackedBytes) && SHA256.test(entry.sha256) && SHA256.test(entry.programSha256)
    && typeof entry.program === 'string' && safeSegments(entry.program) !== null
    && Array.isArray(args) && args.every((arg) => typeof arg === 'string') && areSoundModels(models, entry.sha256, isAllowedUrl);
  if (!isSound) throw new Error(`The list of voice parts is not valid for ${system}.`);
  return { ...entry, args };
}

async function readFreeBytes(folder) {
  const { bavail, bsize } = await fs.statfs(folder);
  return bavail * bsize;
}

async function sizeOf(file) {
  try {
    return (await fs.stat(file)).size;
  } catch (error) {
    if (error.code === 'ENOENT') return 0;
    throw error;
  }
}

function sumOf(items, valueOf) {
  return items.reduce((total, item) => total + valueOf(item), 0);
}

function inMegabytes(bytes) {
  return `${Math.max(1, Math.ceil(bytes / 1e6))} MB`;
}

function createVoiceParts({ folder, parts, fetchImpl = fetch, freeBytes = readFreeBytes, isAllowedUrl = isDownloadUrl, stallMs = STALL_MS, fullCheckBytes }) {
  let base = folder;
  const partialOf = (item) => path.join(base, `${item.sha256}.part`);
  const models = parts ? parts.models || [] : [];
  const installed = path.join(folder, INSTALLED_FOLDER);
  const fileList = `${folder}.files.json`;

  function command() {
    return { program: path.join(installed, ...safeSegments(parts.program)), args: parts.args, cwd: installed };
  }

  function readRecord() {
    try {
      return JSON.parse(nodeFs.readFileSync(path.join(base, RECORD), 'utf8')) || {};
    } catch (error) {
      return {};
    }
  }

  async function saveRecord(programSha256, knownModels) {
    const file = await openToWrite(path.join(base, RECORD));
    try {
      await file.writeFile(`${JSON.stringify({ sha256: programSha256, models: knownModels.map((model) => model.sha256) })}\n`);
    } finally {
      await file.close();
    }
  }

  function isPlainFile(segments, bytes) {
    if (!isPlainPath(folder, segments)) return false;
    const stats = nodeFs.lstatSync(path.join(folder, ...segments), { throwIfNoEntry: false });
    return Boolean(stats) && stats.isFile() && (bytes === undefined || stats.size === bytes);
  }

  function placeOf(model) {
    return modelSegments(model.path);
  }

  function isProgramInstalled() {
    return Boolean(parts) && readRecord().sha256 === parts.sha256 && isPlainFile([INSTALLED_FOLDER, ...safeSegments(parts.program)]);
  }

  function knownModels() {
    const { models: recorded } = readRecord();
    return models.filter((model) => Array.isArray(recorded) && recorded.includes(model.sha256) && isPlainFile(placeOf(model), model.bytes));
  }

  function missingModels() {
    const known = knownModels();
    return models.filter((model) => !known.includes(model));
  }

  function isInstalled() {
    return isProgramInstalled() && missingModels().length === 0;
  }

  function whatIsMissing() {
    if (!isProgramInstalled() || missingModels().length === 0) return '';
    return `Arty was not started, because these models are missing or not whole: ${missingModels().map((model) => model.path).join(', ')}. Press Try again to fetch them.`;
  }

  async function readFileList() {
    try {
      const { sha256, files, models: aboutModels = {} } = JSON.parse(await fs.readFile(fileList, 'utf8'));
      return { files: sha256 === parts.sha256 ? files : null, aboutModels };
    } catch (error) {
      if (error.code === 'ENOENT' || error instanceof SyntaxError) return { files: null, aboutModels: {} };
      throw error;
    }
  }

  async function isProgramUnchanged(files, stopper) {
    const program = safeSegments(parts.program).join('/');
    if (files === null || files[program]?.sha256 !== parts.programSha256) return false;
    return areFilesUnchanged(installed, files, { program, fullCheckBytes, stopper });
  }

  async function checkedCommand(signal) {
    if (whatIsMissing()) throw new Error(whatIsMissing());
    if (!parts) throw new Error(NO_PARTS);
    await closeToOthers(folder);
    const { files, aboutModels } = await readFileList();
    const stopper = stopperFor(signal);
    const [isProgramWhole, changed] = await allEnded([
      isInstalled() && isProgramUnchanged(files, stopper),
      changedModels(folder, knownModels(), aboutModels, { fullCheckBytes, stopper }),
    ], undefined, stopper);
    stopper.signal.throwIfAborted();
    stopper.stop();
    if (isProgramWhole && changed.length === 0) return command();
    await inOwnFolder(() => saveRecord(isProgramWhole ? parts.sha256 : '', knownModels().filter((model) => !changed.includes(model))));
    throw new Error(WAS_CHANGED);
  }

  function toFetch() {
    if (!parts) return [];
    return [...(isProgramInstalled() ? [] : [parts]), ...missingModels()];
  }

  function sizes() {
    return { download: sumOf(toFetch(), (item) => item.bytes), unpacked: parts.unpackedBytes + sumOf(models, (model) => model.bytes) };
  }

  function hosts() {
    return [...new Set(toFetch().map((item) => new URL(item.url).host))];
  }

  function hasFiles() {
    return nodeFs.existsSync(folder);
  }

  function hasStartedDownload() {
    return toFetch().some((item) => nodeFs.existsSync(partialOf(item)));
  }

  async function prepareFolder() {
    await fs.mkdir(folder, { recursive: true, mode: PRIVATE_FOLDER_MODE });
    if (!(await fs.lstat(folder)).isDirectory()) throw new Error(`${folder} is not a plain folder, so nothing was downloaded.`);
    await closeToOthers(folder);
  }

  async function inOwnFolder(work) {
    await inFolder(folder, [], async (held) => {
      base = held;
      try {
        await work();
      } finally {
        base = folder;
      }
    });
  }

  async function checkSpace(items) {
    const have = await Promise.all(items.map(async (item) => Math.min(await sizeOf(partialOf(item)), item.bytes)));
    const needed = sumOf(items, (item) => item.bytes) - sumOf(have, (bytes) => bytes) + (items.includes(parts) ? parts.unpackedBytes : 0) + SPARE_BYTES;
    const free = await freeBytes(folder);
    if (free < needed) throw new Error(`There is not enough free space: ${inMegabytes(needed)} is needed and ${inMegabytes(free)} is free.`);
  }

  async function startResponse(item, have, signal) {
    const headers = { 'Accept-Encoding': 'identity', ...(have > 0 ? { Range: `bytes=${have}-` } : {}) };
    const response = await fetchImpl(item.url, { headers, signal });
    if (response.url && !isAllowedUrl(response.url)) throw new Error('The download was sent on to an address that is not https.');
    return response;
  }

  async function fetchRest(item, have, signal, onBytes) {
    const partial = partialOf(item);
    const stalled = new AbortController();
    let stallTimer = null;
    const waitAgain = () => {
      clearTimeout(stallTimer);
      stallTimer = setTimeout(() => stalled.abort(new Error('The download stopped moving.')), stallMs);
    };
    waitAgain();
    try {
      const response = await startResponse(item, have, AbortSignal.any([signal, stalled.signal]));
      const goesOn = response.status === PARTIAL_CONTENT && String(response.headers.get('content-range')).startsWith(`bytes ${have}-`);
      if (response.status === RANGE_NOT_SATISFIABLE) await (await openToWrite(partial)).close();
      if (!response.ok || (response.status === PARTIAL_CONTENT && !goesOn)) throw new Error(`The download server answered ${response.status}.`);
      let done = goesOn ? have : 0;
      const file = await openToWrite(partial, { goesOn });
      try {
        for await (const chunk of response.body) {
          waitAgain();
          done += chunk.length;
          if (done > item.bytes) break;
          await file.writeFile(chunk);
          onBytes(done);
        }
      } finally {
        await file.close();
      }
      return done;
    } finally {
      clearTimeout(stallTimer);
    }
  }

  async function download(item, signal, onBytes) {
    const have = await sizeOf(partialOf(item));
    if (have === item.bytes) return;
    const done = await fetchRest(item, have < item.bytes ? have : 0, signal, onBytes);
    if (done < item.bytes) throw new Error('The download ended too early. What is here is kept.');
    if (done > item.bytes) await refuseDownload(item);
  }

  async function refuseDownload(item) {
    await fs.rm(partialOf(item), { force: true });
    throw new Error('The download is not the file it should be, so it was deleted and nothing was unpacked.');
  }

  async function checkDownload(item, signal, onProgress) {
    onProgress({ step: 'check', done: 0, total: 0 });
    const checksum = await checksumOf(partialOf(item), { signal });
    if (await sizeOf(partialOf(item)) !== item.bytes || checksum !== item.sha256) await refuseDownload(item);
  }

  async function fetchAll(items, signal, onProgress) {
    const total = sumOf(items, (item) => item.bytes);
    let before = 0;
    for (const item of items) {
      const start = before;
      await download(item, signal, (done) => onProgress({ step: 'download', done: start + done, total }));
      await checkDownload(item, signal, onProgress);
      before += item.bytes;
    }
  }

  async function unpack(signal, onProgress) {
    const place = path.join(base, UNPACKING_FOLDER);
    await removeOwn(place);
    await fs.mkdir(place);
    return inFolder(place, [], (unpacking) => unpackInto(unpacking, signal, onProgress));
  }

  async function unpackInto(unpacking, signal, onProgress) {
    let checksums = {};
    await pipeline(nodeFs.createReadStream(partialOf(parts)), zlib.createGunzip(), async (source) => {
      checksums = await unpackTar(source, {
        folder: unpacking, maxBytes: parts.unpackedBytes, onBytes: (done) => onProgress({ step: 'unpack', done, total: parts.unpackedBytes }),
      });
    }, { signal });
    const program = path.join(unpacking, ...safeSegments(parts.program));
    if (!nodeFs.existsSync(program)) throw new Error('The archive has no program in it.');
    if (await checksumOf(program, { signal }) !== parts.programSha256) throw new Error('The program in the archive is not the one it should be.');
    return checksums;
  }

  async function putProgramInPlace() {
    await removeOwn(path.join(base, INSTALLED_FOLDER));
    await fs.rename(path.join(base, UNPACKING_FOLDER), path.join(base, INSTALLED_FOLDER));
  }

  async function saveFileList(files) {
    const aboutModels = await describeFiles(base, Object.fromEntries(models.map((model) => [model.path, model.sha256])));
    await fs.rm(fileList, { force: true });
    await fs.writeFile(fileList, JSON.stringify({ sha256: parts.sha256, files, models: aboutModels }), { mode: PRIVATE_FILE_MODE, flag: 'wx' });
  }

  async function putModelInPlace(model) {
    const segments = placeOf(model);
    await inFolder(base, segments.slice(0, -1), async (held) => {
      const place = path.join(held, segments.at(-1));
      await removeOwn(place);
      await fs.rename(partialOf(model), place);
    }, { isMade: true });
  }

  async function removeOtherModels() {
    const place = path.join(base, MODELS_FOLDER);
    if (!nodeFs.lstatSync(place, { throwIfNoEntry: false })) return;
    const listed = new Set(models.map((model) => path.join(...modelSegments(model.path).slice(1))));
    await clearFolder(place, (name) => listed.has(name));
  }

  async function putInPlace(items, checksums) {
    const hasNewProgram = items.includes(parts);
    const inPlace = models.filter((model) => !items.includes(model));
    await saveRecord(hasNewProgram ? '' : parts.sha256, inPlace);
    for (const model of models.filter((candidate) => items.includes(candidate))) {
      await putModelInPlace(model);
      inPlace.push(model);
    }
    if (hasNewProgram) await putProgramInPlace();
    await saveFileList(hasNewProgram ? await describeFiles(path.join(base, INSTALLED_FOLDER), checksums) : (await readFileList()).files);
    await saveRecord(parts.sha256, inPlace);
    await fs.rm(partialOf(parts), { force: true });
    await removeOtherModels();
  }

  async function install({ signal, onProgress = () => {} }) {
    await prepareFolder();
    await inOwnFolder(() => installHere(signal, onProgress));
  }

  async function installHere(signal, onProgress) {
    const items = toFetch();
    await checkSpace(items);
    for (const item of items) await (await openToWrite(partialOf(item), { goesOn: true })).close();
    await fetchAll(items, signal, onProgress);
    try {
      const checksums = items.includes(parts) ? await unpack(signal, onProgress) : {};
      signal.throwIfAborted();
      await putInPlace(items, checksums);
    } finally {
      await removeOwn(path.join(base, UNPACKING_FOLDER));
    }
  }

  async function remove() {
    await removeOwn(folder);
    await fs.rm(fileList, { force: true });
  }

  return { command, checkedCommand, isInstalled, whatIsMissing, sizes, hosts, hasFiles, hasStartedDownload, install, remove };
}

module.exports = { createVoiceParts, inMegabytes, partsFor, NO_PARTS };
