const fs = require('node:fs');

const KEY_FORMAT = /^[\x21-\x7e]{8,500}$/;
const PRIVATE_FILE_MODE = 0o600;
const NOT_REAL_BACKENDS = new Set(['basic_text', 'unknown']);
const CANNOT_READ = 'The saved key could not be read. Type it again.';
const NOT_A_KEY = 'That does not look like an app key.';

function isKey(value) {
  return typeof value === 'string' && KEY_FORMAT.test(value);
}

function createArtyKey({ file, safeStorage, platform = process.platform }) {
  let inMemory = '';
  let isUnreadable = false;

  function isKept() {
    if (!safeStorage.isEncryptionAvailable()) return false;
    return platform !== 'linux' || !NOT_REAL_BACKENDS.has(safeStorage.getSelectedStorageBackend());
  }

  function isOnDisk() {
    return fs.existsSync(file);
  }

  function has() {
    return inMemory !== '' || (!isUnreadable && isOnDisk() && isKept());
  }

  function read() {
    if (inMemory !== '' || !has()) return inMemory;
    try {
      return safeStorage.decryptString(fs.readFileSync(file));
    } catch (error) {
      isUnreadable = true;
      throw new Error(CANNOT_READ, { cause: error });
    }
  }

  function remove() {
    inMemory = '';
    isUnreadable = false;
    fs.rmSync(file, { force: true });
  }

  function writeEncrypted(key) {
    const temporary = `${file}.${process.pid}.tmp`;
    fs.rmSync(temporary, { force: true });
    fs.writeFileSync(temporary, safeStorage.encryptString(key), { mode: PRIVATE_FILE_MODE, flag: 'wx' });
    fs.renameSync(temporary, file);
  }

  function store(key) {
    if (!isKey(key)) return { ok: false, error: NOT_A_KEY };
    try {
      remove();
      if (isKept()) writeEncrypted(key);
      else inMemory = key;
    } catch (error) {
      return { ok: false, error: `The key could not be saved: ${error.message}` };
    }
    return { ok: true };
  }

  return { isKept, isOnDisk, has, read, store, remove };
}

module.exports = { createArtyKey, isKey, NOT_A_KEY };
