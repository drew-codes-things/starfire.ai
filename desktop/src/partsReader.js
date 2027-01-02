const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { parentPort, workerData } = require('node:worker_threads');

const { O_NOFOLLOW = 0, O_RDONLY } = fs.constants;
const piece = Buffer.allocUnsafeSlow(1024 * 1024);

function checksumOf(file, size) {
  const hash = crypto.createHash('sha256');
  const handle = fs.openSync(file, O_RDONLY | O_NOFOLLOW);
  try {
    let total = 0;
    let length;
    do {
      length = fs.readSync(handle, piece, 0, piece.length, null);
      total += length;
      hash.update(piece.subarray(0, length));
    } while (length === piece.length || (length > 0 && total < size));
  } finally {
    fs.closeSync(handle);
  }
  return hash.digest('hex');
}

function isUnchanged({ name, sha256, size, mtimeMs, ctimeMs, isReadWhole }) {
  const file = path.join(workerData.folder, name);
  const about = fs.lstatSync(file);
  const isSameInTime = about.mtimeMs === mtimeMs && about.ctimeMs === ctimeMs;
  return about.isFile() && about.size === size && ((isSameInTime && !isReadWhole) || checksumOf(file, size) === sha256);
}

parentPort.on('message', (files) => {
  parentPort.postMessage(files.filter((file) => !isUnchanged(file)).map((file) => file.name));
});
