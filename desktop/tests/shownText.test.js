const test = require('node:test');
const assert = require('node:assert/strict');
const { hasHiddenCharacters, shownPieces, helperMarkedPieces, plainText } = require('../src/shownText');
const { lineDiff } = require('../src/lineDiff');

test('hidden characters are marked with their code and kept apart from plain text', () => {
  assert.deepEqual(shownPieces('ls\u202e -a'), [{ text: 'ls', isHidden: false }, { text: '\\u202e', isHidden: true }, { text: ' -a', isHidden: false }]);
  assert.deepEqual(shownPieces('a\\u202eb'), [{ text: 'a\\u202eb', isHidden: false }]);
  assert.deepEqual(shownPieces(''), [{ text: '', isHidden: false }]);
});

test('every kind of character that cannot be seen is found', () => {
  for (const hidden of ['\u0000', '\u001b', '\t', '\r', '\u007f', '\u00a0', '\u00ad', '\u034f', '\u200b', '\u200d', '\u2028', '\u2066', '\u2800', '\u3000', '\u3164', '\ufeff', '\ufe0f', '\u{e0041}', '\u{e0100}', '\ud800', '\ue000']) {
    assert.equal(hasHiddenCharacters(`a${hidden}b`), true, hidden.codePointAt(0).toString(16));
  }
  assert.equal(hasHiddenCharacters('plain text, \u00e9 and \u65e5\u672c'), false);
});

const UNSEEN_CODES = [
  0x0, 0x7, 0x9, 0xb, 0xd, 0x1b, 0x7f, 0x85, 0xa0, 0xad, 0x34f, 0x378, 0x61c, 0x115f, 0x1160, 0x1680, 0x17b4, 0x17b5, 0x180b, 0x180e, 0x180f, 0x2000, 0x2007, 0x2009, 0x200b, 0x200c, 0x200d, 0x200e,
  0x200f, 0x2028, 0x2029, 0x202a, 0x202e, 0x202f, 0x205f, 0x2060, 0x2064, 0x2066, 0x2069, 0x206f, 0x2800, 0x3000, 0x303f, 0x3164, 0xd800, 0xe000, 0xfe00, 0xfe0f, 0xfeff, 0xffa0, 0xfff0, 0xfff9, 0xfffc, 0x13441,
  0x13442, 0x16fe4, 0x1bca0, 0x1d159, 0x1d173, 0x1da7f, 0x1da80, 0xe0001, 0xe0041, 0xe0100, 0x10fffd,
];

test('letters that draw nothing are found by what Unicode says of them, and the blank ones by name', () => {
  assert.ok(new Set(UNSEEN_CODES).size >= 60);
  const missed = UNSEEN_CODES.filter((code) => !hasHiddenCharacters(`a${String.fromCodePoint(code)}b`)).map((code) => code.toString(16));
  assert.deepEqual(missed, []);
  assert.equal(shownPieces('rm\u{1d159}x')[1].text, '\\u{1d159}');
  for (const seen of ['a b', '\u05d0', '\u0e01\u0e49', '\u{1f600}', '\u2205', '\u2423', '\u{1d15e}']) assert.equal(hasHiddenCharacters(seen), false, seen);
});

test('tabs can be kept as they are in files, where they are ordinary', () => {
  assert.deepEqual(shownPieces('\tif x:\u200b', { keepsTabs: true }), [{ text: '\tif x:', isHidden: false }, { text: '\\u200b', isHidden: true }]);
});

test('the marks ArtyCode puts in a diff are told apart from the same text really being in the file', () => {
  assert.deepEqual(helperMarkedPieces('\tx\\u200by'), [{ text: '\tx', isHidden: false }, { text: '\\u200b', isHidden: true }, { text: 'y', isHidden: false }]);
  assert.deepEqual(helperMarkedPieces('x\\\\u200by'), [{ text: 'x\\u200by', isHidden: false }]);
  assert.deepEqual(helperMarkedPieces('a\\\\\\n'), [{ text: 'a\\\\n', isHidden: false }]);
  assert.deepEqual(helperMarkedPieces('a\u00a0'), [{ text: 'a', isHidden: false }, { text: '\\u00a0', isHidden: true }]);
  assert.deepEqual(helperMarkedPieces(''), [{ text: '', isHidden: false }]);
});

test('plain text keeps its lines', () => {
  assert.equal(plainText('a\u0007\nb'), 'a\\u0007\nb');
});

test('a diff shows every changed line and folds far away ones', () => {
  const before = Array.from({ length: 30 }, (_, index) => `line ${index}`);
  const after = [...before];
  after[15] = 'changed';
  after.push('added');
  const lines = lineDiff(before.join('\n'), after.join('\n'));
  assert.deepEqual(lines.filter((line) => line.kind === 'removed').map((line) => line.text), ['line 15']);
  assert.deepEqual(lines.filter((line) => line.kind === 'added').map((line) => line.text), ['changed', 'added']);
  assert.equal(lines[0].kind, 'folded');
  const shown = lines.reduce((count, line) => count + (line.kind === 'folded' ? line.count : 1), 0);
  assert.equal(shown, 32);
});

test('a new file is all added lines, and a huge change is never cut', () => {
  assert.deepEqual(lineDiff(null, 'a\nb'), [{ kind: 'added', text: 'a' }, { kind: 'added', text: 'b' }]);
  const many = (word) => Array.from({ length: 3000 }, (_, index) => `${word} ${index}`).join('\n');
  const lines = lineDiff(many('old'), many('new'));
  assert.equal(lines.filter((line) => line.kind === 'added').length, 3000);
  assert.equal(lines.filter((line) => line.kind === 'removed').length, 3000);
});
