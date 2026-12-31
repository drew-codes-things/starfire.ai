const crypto = require('node:crypto');
const nodeFs = require('node:fs');
const fs = require('node:fs/promises');
const path = require('node:path');
const { pipeline } = require('node:stream/promises');

const FULL_CHECK_BYTES = 100 * 1000 * 1000;
const FULL_CHECK_FILES = 3000;
const AT_ONCE = 8;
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

async function isFileUnchanged(file, known, isReadWhole) {
  const about = await fs.lstat(file);
  const isSameInTime = about.mtimeMs === known.mtimeMs && about.ctimeMs === known.ctimeMs;
  return about.isFile() && about.size === known.size && ((isSameInTime && !isReadWhole) || await checksumOf(file) === known.sha256);
}

async function describeFiles(folder, checksums) {
  const files = {};
  await forEachFile(Object.keys(checksums), async (name) => {
    files[name] = { sha256: checksums[name], ...await aboutFile(path.join(folder, name)) };
  });
  return files;
}

async function areFilesUnchanged(folder, files, { program, fullCheckBytes = FULL_CHECK_BYTES }) {
  const names = Object.keys(files);
  const present = await filesIn(folder);
  if (present.length !== names.length || !present.every((name) => Object.hasOwn(files, name))) return false;
  const isSmall = names.length <= FULL_CHECK_FILES && names.reduce((total, name) => total + files[name].size, 0) <= fullCheckBytes;
  let isUnchanged = true;
  await forEachFile(names, async (name) => {
    if (isUnchanged && !(await isFileUnchanged(path.join(folder, name), files[name], isSmall || name === program || SCRIPT.test(name)))) isUnchanged = false;
  });
  return isUnchanged;
}

async function changedModels(folder, models, known, { fullCheckBytes = FULL_CHECK_BYTES }) {
  const isSmall = models.reduce((total, model) => total + model.bytes, 0) <= fullCheckBytes;
  const changed = [];
  for (const model of models) {
    const { mtimeMs, ctimeMs } = known[model.path] || {};
    if (!(await isFileUnchanged(path.join(folder, model.path), { sha256: model.sha256, size: model.bytes, mtimeMs, ctimeMs }, isSmall))) changed.push(model);
  }
  return changed;
}

module.exports = { areFilesUnchanged, changedModels, checksumOf, describeFiles };
