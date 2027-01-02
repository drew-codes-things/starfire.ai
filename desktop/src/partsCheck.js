const crypto = require('node:crypto');
const nodeFs = require('node:fs');
const fs = require('node:fs/promises');
const path = require('node:path');
const { pipeline } = require('node:stream/promises');
const { setTimeout: delay } = require('node:timers/promises');
const { Worker } = require('node:worker_threads');

const READER = path.join(__dirname, 'partsReader.js');
const FULL_CHECK_BYTES = 100 * 1000 * 1000;
const FULL_CHECK_FILES = 3000;
const AT_ONCE = 8;
const FILES_IN_A_TURN = 64;
const OWN_TURN_BYTES = 1000 * 1000;
const OTHERS_END_MS = 1000;
const WAS_STOPPED = 'The check of the voice parts was stopped.';
const SCRIPT = /\.(py|pyw|pyc|pth|js|mjs|cjs|sh|bat|cmd|ps1)$/i;

async function checksumOf(file, options = {}) {
  const hash = crypto.createHash('sha256');
  await pipeline(nodeFs.createReadStream(file), hash, options);
  return hash.digest('hex');
}

async function forEachFile(names, work) {
  const waiting = names.values();
  const workOff = async () => { for (const name of waiting) await work(name); };
  await Promise.all(Array.from({ length: AT_ONCE }, workOff));
}

async function filesIn(folder, below = '') {
  const entries = await fs.readdir(path.join(folder, below), { withFileTypes: true });
  const found = await Promise.all(entries.map((entry) => {
    const name = below ? `${below}/${entry.name}` : entry.name;
    return entry.isDirectory() ? filesIn(folder, name) : [name];
  }));
  return found.flat();
}

async function aboutFile(file) {
  const { size, mtimeMs, ctimeMs } = await fs.lstat(file);
  return { size, mtimeMs, ctimeMs };
}

async function describeFiles(folder, checksums) {
  const files = {};
  await forEachFile(Object.keys(checksums), async (name) => {
    files[name] = { sha256: checksums[name], ...await aboutFile(path.join(folder, name)) };
  });
  return files;
}

function turnsOf(files) {
  const hasOwnTurn = (file) => file.isReadWhole && file.size > OWN_TURN_BYTES;
  const turns = files.filter(hasOwnTurn).sort((one, other) => other.size - one.size).map((file) => [file]);
  const others = files.filter((file) => !hasOwnTurn(file));
  for (let from = 0; from < others.length; from += FILES_IN_A_TURN) turns.push(others.slice(from, from + FILES_IN_A_TURN));
  return turns;
}

function stopperFor(signal) {
  const stopper = new AbortController();
  const stop = (error) => stopper.abort(error);
  const stopWithSignal = () => stop(signal.reason?.name === 'AbortError' ? new Error(WAS_STOPPED) : signal.reason);
  if (signal?.aborted) stopWithSignal();
  else signal?.addEventListener('abort', stopWithSignal, { once: true, signal: stopper.signal });
  return { signal: stopper.signal, stop };
}

function workOffTurns(folder, waiting, { signal, stop }) {
  return new Promise((resolve, reject) => {
    const changed = [];
    const reader = new Worker(READER, { workerData: { folder } });
    let settle = null;
    const end = (outcome) => {
      if (settle) return;
      settle = outcome;
      reader.terminate();
    };
    const endStopped = () => end(() => reject(signal.reason));
    const giveNext = () => {
      const { done, value } = waiting.next();
      if (done) end(() => resolve(changed));
      else reader.postMessage(value);
    };
    signal.addEventListener('abort', endStopped, { once: true });
    reader.on('message', (names) => {
      changed.push(...names);
      if (!settle) giveNext();
    });
    reader.on('error', stop);
    reader.on('exit', () => {
      if (!settle) stop(new Error('The check of the voice parts ended too early.'));
      signal.removeEventListener('abort', endStopped);
      settle();
    });
    giveNext();
  });
}

function whenStopped(signal) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) reject(signal.reason);
    else signal.addEventListener('abort', () => reject(signal.reason), { once: true });
  });
}

async function allEnded(works, waitMs = OTHERS_END_MS, { signal, stop } = stopperFor()) {
  try {
    return await Promise.race([Promise.all(works), whenStopped(signal)]);
  } catch (error) {
    stop(error);
    const waiting = new AbortController();
    await Promise.race([Promise.allSettled(works), delay(waitMs, undefined, { signal: waiting.signal })]);
    waiting.abort();
    throw error;
  }
}

async function changedFiles(folder, files, stopper) {
  stopper.signal.throwIfAborted();
  const turns = turnsOf(files);
  const waiting = turns.values();
  const changed = await allEnded(Array.from({ length: Math.min(AT_ONCE, turns.length) }, () => workOffTurns(folder, waiting, stopper)), OTHERS_END_MS, stopper);
  return new Set(changed.flat());
}

async function areFilesUnchanged(folder, files, { program, fullCheckBytes = FULL_CHECK_BYTES, signal, stopper = stopperFor(signal) }) {
  const names = Object.keys(files);
  const present = await filesIn(folder);
  if (present.length !== names.length || !present.every((name) => Object.hasOwn(files, name))) return false;
  const isSmall = names.length <= FULL_CHECK_FILES && names.reduce((total, name) => total + files[name].size, 0) <= fullCheckBytes;
  const known = names.map((name) => ({ ...files[name], name, isReadWhole: isSmall || name === program || SCRIPT.test(name) }));
  return (await changedFiles(folder, known, stopper)).size === 0;
}

async function changedModels(folder, models, known, { fullCheckBytes = FULL_CHECK_BYTES, stopper }) {
  const isSmall = models.reduce((total, model) => total + model.bytes, 0) <= fullCheckBytes;
  const files = models.map((model) => {
    const { mtimeMs, ctimeMs } = known[model.path] || {};
    return { name: model.path, sha256: model.sha256, size: model.bytes, mtimeMs, ctimeMs, isReadWhole: isSmall };
  });
  const changed = await changedFiles(folder, files, stopper);
  return models.filter((model) => changed.has(model.path));
}

module.exports = { allEnded, areFilesUnchanged, changedModels, checksumOf, describeFiles, stopperFor };
