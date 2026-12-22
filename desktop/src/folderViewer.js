const fs = require('node:fs');
const path = require('node:path');
const { createFolderGuard, isSecretName } = require('./folderGuard');
const { shownPieces, hasHiddenCharacters } = require('./shownText');

const MAX_SHOWN_ENTRIES = 2000;
const MAX_SHOWN_BYTES = 1024 * 1024;

function refused(error) {
  return { ok: false, error };
}

function createFolderViewer(folder) {
  const guard = createFolderGuard({ root: folder });

  function list(relative) {
    const place = guard.check(relative);
    if (!place.ok) return refused(place.message);
    let found;
    try {
      found = fs.readdirSync(place.real, { withFileTypes: true });
    } catch (error) {
      return refused('That folder could not be opened.');
    }
    const shown = found.filter((entry) => (entry.isFile() || entry.isDirectory()) && !isSecretName(entry.name) && !hasHiddenCharacters(entry.name)
      && guard.check(path.join(place.real, entry.name)).reason !== 'secret');
    const entries = shown.map((entry) => ({ name: entry.name, isFolder: entry.isDirectory() }))
      .sort((one, other) => Number(other.isFolder) - Number(one.isFolder) || one.name.localeCompare(other.name));
    return { ok: true, place: place.relative, entries: entries.slice(0, MAX_SHOWN_ENTRIES), leftOut: found.length - Math.min(entries.length, MAX_SHOWN_ENTRIES) };
  }

  function read(relative) {
    const place = guard.check(relative);
    if (!place.ok) return refused(place.message);
    let file;
    try {
      file = fs.openSync(place.real, fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW || 0) | (fs.constants.O_NONBLOCK || 0));
      const about = fs.fstatSync(file);
      if (!about.isFile()) return refused('That is not a file.');
      if (about.size > MAX_SHOWN_BYTES) return refused('That file is too large to show here.');
      const bytes = fs.readFileSync(file);
      if (bytes.includes(0)) return refused('That is not a text file.');
      return { ok: true, place: place.relative, lines: bytes.toString('utf8').split(/\r?\n/).map((line) => shownPieces(line, { keepsTabs: true })) };
    } catch (error) {
      return refused('That file could not be opened.');
    } finally {
      if (file !== undefined) fs.closeSync(file);
    }
  }

  return { name: path.basename(guard.root), list, read };
}

module.exports = { createFolderViewer };
