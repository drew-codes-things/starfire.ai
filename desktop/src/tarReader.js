const { createHash } = require('node:crypto');
const fs = require('node:fs/promises');
const path = require('node:path');
const { inFolder } = require('./ownFolder');

const BLOCK_BYTES = 512;
const CHECKSUM_AT = 148;
const CHECKSUM_BYTES = 8;
const SPACE = 32;
const FILE_KINDS = new Set(['0', '\0']);
const FOLDER_KIND = '5';
const OCTAL = /^[0-7]+$/;
const FORBIDDEN_IN_NAMES = /[\u0000-\u001f\u007f<>:"|?*\\\ufffd]/;
const ENDS_BADLY = /[. ]$/;
const WINDOWS_DEVICE = /^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$/i;
const RUNNABLE_BIT = 0o100;
const RUNNABLE_MODE = 0o755;
const PLAIN_MODE = 0o644;
const MAX_ENTRIES = 100000;
const CUT_SHORT = 'The archive is cut short.';

function safeSegments(name) {
  const segments = String(name).replace(/^\.\//, '').replace(/\/$/, '').split('/');
  const isSafe = segments.every((segment) => segment !== '' && !FORBIDDEN_IN_NAMES.test(segment) && !ENDS_BADLY.test(segment) && !WINDOWS_DEVICE.test(segment));
  return isSafe ? segments : null;
}

function textAt(header, start, length) {
  const field = header.subarray(start, start + length);
  const end = field.indexOf(0);
  return (end === -1 ? field : field.subarray(0, end)).toString('utf8');
}

function numberAt(header, start, length) {
  const text = textAt(header, start, length).trim();
  if (!OCTAL.test(text)) throw new Error('The archive has a number that cannot be read.');
  return parseInt(text, 8);
}

function checksumOf(header) {
  let sum = 0;
  for (let index = 0; index < BLOCK_BYTES; index += 1) {
    sum += index >= CHECKSUM_AT && index < CHECKSUM_AT + CHECKSUM_BYTES ? SPACE : header[index];
  }
  return sum;
}

function readHeader(header) {
  if (numberAt(header, CHECKSUM_AT, CHECKSUM_BYTES) !== checksumOf(header)) throw new Error('The archive is damaged.');
  const prefix = textAt(header, 257, 5) === 'ustar' ? textAt(header, 345, 155) : '';
  const name = textAt(header, 0, 100);
  return { name: prefix ? `${prefix}/${name}` : name, mode: numberAt(header, 100, 8), size: numberAt(header, 124, 12), kind: String.fromCharCode(header[156]) };
}

function createByteReader(source) {
  const iterator = source[Symbol.asyncIterator]();
  let held = Buffer.alloc(0);

  async function some(most) {
    while (held.length === 0) {
      const { done, value } = await iterator.next();
      if (done) throw new Error(CUT_SHORT);
      held = value;
    }
    const taken = held.subarray(0, most);
    held = held.subarray(taken.length);
    return taken;
  }

  async function exactly(length) {
    const pieces = [];
    let missing = length;
    while (missing > 0) {
      const piece = await some(missing);
      pieces.push(piece);
      missing -= piece.length;
    }
    return Buffer.concat(pieces);
  }

  async function drain() {
    held = Buffer.alloc(0);
    while (!(await iterator.next()).done) held = Buffer.alloc(0);
  }

  return { some, exactly, drain };
}

async function writeFile(reader, target, { size, mode }) {
  const handle = await fs.open(target, 'wx', (mode & RUNNABLE_BIT) === 0 ? PLAIN_MODE : RUNNABLE_MODE);
  const hash = createHash('sha256');
  try {
    let missing = size;
    while (missing > 0) {
      const piece = await reader.some(missing);
      hash.update(piece);
      await handle.writeFile(piece);
      missing -= piece.length;
    }
  } finally {
    await handle.close();
  }
  await reader.exactly((BLOCK_BYTES - (size % BLOCK_BYTES)) % BLOCK_BYTES);
  return hash.digest('hex');
}

async function unpackTar(source, { folder, maxBytes, maxEntries = MAX_ENTRIES, onBytes = () => {} }) {
  const reader = createByteReader(source);
  const checksums = {};
  let unpacked = 0;
  let entries = 0;
  for (;;) {
    const header = await reader.exactly(BLOCK_BYTES);
    if (header.every((byte) => byte === 0)) break;
    entries += 1;
    if (entries > maxEntries) throw new Error('The archive holds more files than it may.');
    const entry = readHeader(header);
    const isFolder = entry.kind === FOLDER_KIND;
    if (isFolder && (entry.name === './' || entry.name === '.')) continue;
    if (!isFolder && !FILE_KINDS.has(entry.kind)) throw new Error('The archive holds something that is not a plain file or folder.');
    const segments = safeSegments(entry.name);
    if (!segments || (isFolder && entry.size !== 0)) throw new Error('The archive holds a name that is not allowed.');
    unpacked += entry.size;
    if (unpacked > maxBytes) throw new Error('The archive holds more than it said.');
    if (isFolder) await inFolder(folder, segments, () => {}, { isMade: true });
    else checksums[segments.join('/')] = await inFolder(folder, segments.slice(0, -1), (held) => writeFile(reader, path.join(held, segments.at(-1)), entry), { isMade: true });
    onBytes(unpacked);
  }
  await reader.drain();
  return checksums;
}

module.exports = { safeSegments, unpackTar };
