const HIDDEN = /[\p{Cc}\p{Cf}\p{Cs}\p{Co}\p{Cn}\p{Zl}\p{Zp}\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\uffa0\ufe00-\ufe0f\u{e0100}-\u{e01ef}]|(?! )\p{Zs}/u;
const HIDDEN_RUN = new RegExp(`(?:${HIDDEN.source})+`, 'gu');
const HIDDEN_RUN_BUT_TABS = new RegExp(`(?:(?!\\t)(?:${HIDDEN.source}))+`, 'gu');
const HELPER_MARK = /\\(?:(\\)|(x[0-9a-f]{2}|u[0-9a-f]{4}|U[0-9a-f]{8}))/g;
const SMALLEST_LONG_CODE = 0x10000;

function hasHiddenCharacters(text) {
  return HIDDEN.test(text);
}

function codeOf(character) {
  const code = character.codePointAt(0);
  if (character === '\t') return '\\t';
  if (character === '\r') return '\\r';
  return code < SMALLEST_LONG_CODE ? `\\u${code.toString(16).padStart(4, '0')}` : `\\u{${code.toString(16)}}`;
}

function shownPieces(line, { keepsTabs = false } = {}) {
  const pieces = [];
  let position = 0;
  for (const found of line.matchAll(keepsTabs ? HIDDEN_RUN_BUT_TABS : HIDDEN_RUN)) {
    if (found.index > position) pieces.push({ text: line.slice(position, found.index), isHidden: false });
    pieces.push({ text: [...found[0]].map(codeOf).join(''), isHidden: true });
    position = found.index + found[0].length;
  }
  if (position < line.length || pieces.length === 0) pieces.push({ text: line.slice(position), isHidden: false });
  return pieces;
}

function helperMarkedPieces(line) {
  const pieces = [];
  let plain = '';
  let position = 0;
  const flush = () => {
    if (plain !== '') pieces.push(...shownPieces(plain, { keepsTabs: true }));
    plain = '';
  };
  for (const found of line.matchAll(HELPER_MARK)) {
    plain += line.slice(position, found.index);
    position = found.index + found[0].length;
    if (found[1]) {
      plain += '\\';
    } else {
      flush();
      pieces.push({ text: found[0], isHidden: true });
    }
  }
  plain += line.slice(position);
  flush();
  return pieces.length > 0 ? pieces : [{ text: '', isHidden: false }];
}

function withoutHelperMarks(text) {
  return text.replace(HELPER_MARK, (_, backslash, code) => backslash || String.fromCodePoint(parseInt(code.slice(1), 16)));
}

function plainText(text) {
  return String(text).split('\n').map((line) => shownPieces(line).map((piece) => piece.text).join('')).join('\n');
}

function hasUnusualLetters(text) {
  return /[^\x00-\x7f]/.test(text);
}

module.exports = { hasHiddenCharacters, hasUnusualLetters, shownPieces, helperMarkedPieces, plainText, withoutHelperMarks };
