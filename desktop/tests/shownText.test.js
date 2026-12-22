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
