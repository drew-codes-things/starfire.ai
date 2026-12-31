const crypto = require('node:crypto');
const zlib = require('node:zlib');

const BLOCK_BYTES = 512;

function headerFor({ name, content = '', kind = '0', mode = 0o644, size = content.length, linkName = '' }) {
  const header = Buffer.alloc(BLOCK_BYTES);
  header.write(name, 0, 100);
  header.write(`${mode.toString(8).padStart(7, '0')}\0`, 100);
  header.write(`${size.toString(8).padStart(11, '0')}\0`, 124);
  header.write('00000000000\0', 136);
  header.write('        ', 148);
  header.write(kind, 156);
  header.write(linkName, 157, 100);
  header.write('ustar\u000000', 257);
  const sum = header.reduce((total, byte) => total + byte, 0);
  header.write(`${sum.toString(8).padStart(6, '0')}\0 `, 148);
  return header;
}

function tarball(entries, { hasEnd = true } = {}) {
  const blocks = entries.flatMap((entry) => {
    const content = Buffer.from(entry.content || '');
    return [headerFor(entry), content, Buffer.alloc((BLOCK_BYTES - (content.length % BLOCK_BYTES)) % BLOCK_BYTES)];
  });
  return zlib.gzipSync(Buffer.concat([...blocks, hasEnd ? Buffer.alloc(BLOCK_BYTES * 2) : Buffer.alloc(0)]));
}

function sha256Of(content) {
  return crypto.createHash('sha256').update(content).digest('hex');
}

function contentOf(archive, name) {
  const plain = zlib.gunzipSync(archive);
  const at = plain.indexOf(`${name}\0`);
  if (at === -1) return '';
  const size = parseInt(plain.toString('latin1', at + 124, at + 135), 8);
  return plain.subarray(at + BLOCK_BYTES, at + BLOCK_BYTES + size);
}

function entryFor(archive, url, more = {}) {
  return { url, bytes: archive.length, sha256: sha256Of(archive), unpackedBytes: 100000, program: 'bin/arty', programSha256: sha256Of(contentOf(archive, 'bin/arty')), args: [], ...more };
}

module.exports = { entryFor, sha256Of, tarball };
