const nodeFs = require('node:fs');
const fs = require('node:fs/promises');
const path = require('node:path');

const { O_APPEND, O_CREAT, O_DIRECTORY, O_NOFOLLOW = 0, O_RDONLY, O_WRONLY } = nodeFs.constants;
const HELD_FOLDERS = '/proc/self/fd';
const PRIVATE_FOLDER_MODE = 0o700;
const OTHERS = 0o077;
const LINK_CODES = new Set(['ELOOP', 'ENOTDIR']);
const STILL_IN_USE = new Set(['ENOTEMPTY', 'EEXIST']);
const canHold = process.platform === 'linux' && nodeFs.existsSync(HELD_FOLDERS);

function leadsAway(place) {
  return new Error(`${path.basename(place)} is not a plain folder or file, or leads somewhere else, so nothing was done there.`);
}

async function hold(place) {
  if (!canHold) {
    if (!(await fs.lstat(place)).isDirectory()) throw leadsAway(place);
    return { place, release: async () => {} };
  }
  const isAlreadyHeld = path.dirname(place) === HELD_FOLDERS;
  try {
    const handle = await fs.open(place, O_RDONLY | O_DIRECTORY | (isAlreadyHeld ? 0 : O_NOFOLLOW));
    return { place: `${HELD_FOLDERS}/${handle.fd}`, release: () => handle.close() };
  } catch (error) {
    throw LINK_CODES.has(error.code) ? leadsAway(place) : error;
  }
}

async function holdOrMake(place) {
  try {
    return await hold(place);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
    await fs.mkdir(place);
    return hold(place);
  }
}

async function inFolder(root, segments, work, { isMade = false } = {}) {
  let held = await hold(root);
  try {
    for (const segment of segments) {
      const next = path.join(held.place, segment);
      const inner = await (isMade ? holdOrMake(next) : hold(next));
      await held.release();
      held = inner;
    }
    return await work(held.place);
  } finally {
    await held.release();
  }
}

async function closeToOthers(folder) {
  await inFolder(folder, [], async (held) => {
    if (process.platform === 'win32') return;
    const { mode, uid } = await fs.stat(held);
    if (uid !== process.getuid()) throw new Error(`${folder} belongs to another user of this computer, so nothing was done there.`);
    if ((mode & OTHERS) !== 0) await fs.chmod(held, PRIVATE_FOLDER_MODE);
  });
}

async function openToWrite(file, { goesOn = false } = {}) {
  const found = nodeFs.lstatSync(file, { throwIfNoEntry: false });
  if (found && !found.isFile()) throw leadsAway(file);
  let handle;
  try {
    handle = await fs.open(file, O_WRONLY | O_CREAT | O_NOFOLLOW | (goesOn ? O_APPEND : 0));
  } catch (error) {
    throw LINK_CODES.has(error.code) ? leadsAway(file) : error;
  }
  try {
    const [opened, named] = await Promise.all([handle.stat(), fs.lstat(file)]);
    if (!named.isFile() || !opened.isFile() || opened.nlink > 1) throw leadsAway(file);
    if (!goesOn) await handle.truncate(0);
    return handle;
  } catch (error) {
    await handle.close();
    throw error;
  }
}

async function clearFolder(place, isKept = () => false, within = '') {
  await inFolder(place, [], async (held) => {
    for (const entry of await fs.readdir(held, { withFileTypes: true })) {
      const target = path.join(held, entry.name);
      const name = path.join(within, entry.name);
      if (!entry.isDirectory()) {
        if (!isKept(name)) await fs.unlink(target);
        continue;
      }
      await clearFolder(target, isKept, name);
      await fs.rmdir(target).catch((error) => { if (!STILL_IN_USE.has(error.code)) throw error; });
    }
  });
}

async function removeOwn(place) {
  const stats = nodeFs.lstatSync(place, { throwIfNoEntry: false });
  if (!stats) return;
  if (!stats.isDirectory()) {
    await fs.unlink(place);
    return;
  }
  await clearFolder(place);
  await fs.rmdir(place);
}

function isPlainPath(root, segments) {
  const places = segments.map((segment, index) => path.join(root, ...segments.slice(0, index)));
  return places.every((place) => nodeFs.lstatSync(place, { throwIfNoEntry: false })?.isDirectory());
}

module.exports = { clearFolder, closeToOthers, inFolder, isPlainPath, openToWrite, PRIVATE_FOLDER_MODE, removeOwn };
