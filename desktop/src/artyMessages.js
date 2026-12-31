const { hasHiddenCharacters } = require('./shownText');
const { USES } = require('./artyUses');

const MAX_LINE_CHARS = 64 * 1024;
const PROOF_FORMAT = /^[0-9a-f]{64}$/;
const WHY_FORMAT = /^[a-z]{1,20}$/;
const STACKED_ACCENTS = /\p{M}{4}/u;
const MAX_TITLE_CHARS = 80;
const MAX_WORDS_CHARS = 1000;
const MAX_TOLD_CHARS = 2000;
const MIN_SECONDS = 1;
const MAX_SECONDS = 60;
const SOURCES = new Set(['page', 'picture', 'screen']);
const KINDS = new Set(['heard', 'answer', 'note']);
const READERS = new Map(Object.entries({
  ready: readReady, pong: () => ({}), set: () => ({}), unset: readUnset, used: readEndOfUse, stopped: readEndOfUse, ask: readAsk, withdraw: readWithdraw, told: readTold,
}));

function isCount(value) {
  return Number.isSafeInteger(value) && value > 0;
}

function isUse(value) {
  return typeof value === 'string' && Object.hasOwn(USES, value);
}

function isShowable(text, mostChars) {
  return typeof text === 'string' && text.length <= mostChars * 2 && text.trim() !== '' && [...text].length <= mostChars && !STACKED_ACCENTS.test(text);
}

function isPlainLine(line) {
  return !hasHiddenCharacters(line);
}

function isSourceList(read) {
  return read === undefined || (Array.isArray(read) && read.length <= SOURCES.size && read.every((source) => SOURCES.has(source)) && new Set(read).size === read.length);
}

function isSoundQuestion({ use, id, title, words, until, read }) {
  return isUse(use) && isCount(id) && isShowable(title, MAX_TITLE_CHARS) && isPlainLine(title)
    && isShowable(words, MAX_WORDS_CHARS) && words.split('\n').every(isPlainLine)
    && typeof until === 'number' && until >= MIN_SECONDS && until <= MAX_SECONDS && isSourceList(read);
}

function readReady({ proof, version }) {
  if (typeof proof !== 'string' || !PROOF_FORMAT.test(proof)) return null;
  return version === undefined ? { proof } : { proof, version: isCount(version) ? version : 0 };
}

function readUnset({ why }) {
  return typeof why === 'string' && WHY_FORMAT.test(why) ? { why } : {};
}

function readEndOfUse({ use, id }) {
  return isUse(use) && isCount(id) ? { use, id } : null;
}

function readAsk(message) {
  const { ask, use, id, title, words, until, read } = message;
  if (!isCount(ask)) return null;
  return isSoundQuestion(message) ? { ask, isSound: true, use, id, title, words, until, read } : { ask, isSound: false };
}

function readWithdraw({ ask }) {
  return isCount(ask) ? { ask } : null;
}

function readTold({ kind, words }) {
  return KINDS.has(kind) && isShowable(words, MAX_TOLD_CHARS) ? { kind, words } : null;
}

function checkedMessage(value) {
  if (value === null || typeof value !== 'object') return null;
  const read = READERS.get(value.type);
  const fields = read ? read(value) : null;
  return fields && Object.assign(Object.create(null), { type: value.type }, fields);
}

function messageFrom(line) {
  if (line.length > MAX_LINE_CHARS) return null;
  try {
    return checkedMessage(JSON.parse(line));
  } catch (error) {
    return null;
  }
}

module.exports = { checkedMessage, messageFrom, MAX_LINE_CHARS };
