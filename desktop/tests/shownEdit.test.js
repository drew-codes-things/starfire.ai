const test = require('node:test');
const assert = require('node:assert/strict');
const { plannedText } = require('../src/shownEdit');

const MARK = '\ufeff';

test('an ArtyCode that keeps a byte order mark is shown to keep it, never doubled or made up', () => {
  const planned = (name, args, before) => plannedText(name, args, before, { keepsMark: true });
  const rewritten = (content, before) => planned('write_file', { content, overwrite: true }, before);
  assert.equal(rewritten('new\n', `${MARK}old\r\n`), `${MARK}new\r\n`);
  assert.equal(rewritten(`${MARK}new\n`, `${MARK}old\n`), `${MARK}new\n`);
  assert.equal(rewritten('new\n', 'old\n'), 'new\n');
  assert.equal(rewritten('new\n', null), 'new\n');
  const edit = { old_text: `${MARK}old`, new_text: 'new' };
  assert.equal(planned('edit_file', edit, `${MARK}old\n`), `${MARK}new\n`);
  assert.equal(planned('multi_edit', { edits: [edit] }, `${MARK}old\n`), `${MARK}new\n`);
  assert.equal(planned('edit_file', { old_text: 'missing', new_text: 'new' }, `${MARK}old\n`), null);
});

test('an ArtyCode that does not say it keeps a byte order mark is shown to drop it', () => {
  const edit = { old_text: `${MARK}old`, new_text: 'new' };
  assert.equal(plannedText('write_file', { content: 'new\n', overwrite: true }, `${MARK}old\r\n`), 'new\r\n');
  assert.equal(plannedText('write_file', { content: `${MARK}new\n`, overwrite: true }, `${MARK}old\n`), `${MARK}new\n`);
  assert.equal(plannedText('edit_file', edit, `${MARK}old\n`), 'new\n');
  assert.equal(plannedText('edit_file', { old_text: 'old', new_text: 'new' }, `${MARK}old\n`), `${MARK}new\n`);
  assert.equal(plannedText('multi_edit', { edits: [edit] }, `${MARK}old\n`), 'new\n');
});
