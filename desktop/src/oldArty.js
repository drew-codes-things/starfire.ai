const crypto = require('node:crypto');

const NONCE_BYTES = 16;
const ANSWER_MS = 1500;
const MAX_ANSWER_BYTES = 4096;
const PROOF = /^[0-9a-f]{64}$/;
const TIMED_OUT = 'TimeoutError';

async function readShortAnswer(response) {
  const pieces = [];
  let length = 0;
  for await (const piece of response.body) {
    length += piece.length;
    if (length > MAX_ANSWER_BYTES) throw new Error('The answer is too long.');
    pieces.push(piece);
  }
  return JSON.parse(Buffer.concat(pieces).toString('utf8'));
}

function createOldArtyCheck({ getPort, fetchImpl = fetch, answerMs = ANSWER_MS }) {
  let wasRunning = false;

  async function ask() {
    const nonce = crypto.randomBytes(NONCE_BYTES).toString('hex');
    try {
      const response = await fetchImpl(`http://127.0.0.1:${getPort()}/whoami?nonce=${nonce}`, { redirect: 'error', signal: AbortSignal.timeout(answerMs) });
      return response.ok && PROOF.test((await readShortAnswer(response)).proof);
    } catch (error) {
      return error.name === TIMED_OUT && wasRunning;
    }
  }

  return async function isOldArtyRunning() {
    wasRunning = await ask();
    return wasRunning;
  };
}

module.exports = { createOldArtyCheck };
