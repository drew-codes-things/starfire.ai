const nodeFs = require('node:fs');
const { withoutHelperMarks } = require('./shownText');

const MAX_FILE_BYTES = 4 * 1024 * 1024;
const WINDOWS_LINE_END = '\r\n';
const BYTE_ORDER_MARK = '\ufeff';
const LINE_END_MARK = /\r(?=\n|$)/g;
const LONE_LINE_END_MARK = /\r(?!\n)/;

function currentFile(target, fs = nodeFs) {
  try {
    const about = fs.statSync(target);
    if (!about.isFile() || about.size > MAX_FILE_BYTES) return { isReadable: false, text: null };
    return { isReadable: true, text: fs.readFileSync(target, 'utf8') };
  } catch (error) {
    return { isReadable: error.code === 'ENOENT', text: null };
  }
}

function usesWindowsLineEnds(text) {
  return text !== null && text.includes(WINDOWS_LINE_END);
}

function newTextsOf({ content, source, new_text: newText, edits = [] }) {
  return [content, source, newText, ...edits.map((edit) => edit.new_text)].filter((text) => text !== undefined);
}

function hasUnshownLineEnds(args, before) {
  return newTextsOf(args).some((text) => LONE_LINE_END_MARK.test(text) || (text.includes('\r') && !usesWindowsLineEnds(before)));
}

function withoutLineEndMarks(text) {
  return text.replace(LINE_END_MARK, '');
}

function isStillAsShown(diff, target) {
  const { isReadable, text } = currentFile(target);
  if (!isReadable) return false;
  if (text === null || typeof diff.oldText !== 'string') return text === null && typeof diff.oldText !== 'string';
  return withoutHelperMarks(withoutLineEndMarks(diff.oldText)) === withoutLineEndMarks(text);
}

function exactlyEdited(before, { old_text: oldText, new_text: newText, replace_all: isEverywhere }) {
  const pieces = oldText === '' ? [] : before.split(oldText);
  const places = pieces.length - 1;
  return places === 1 || (places > 1 && isEverywhere) ? pieces.join(newText) : null;
}

function withMarkOf(before, after) {
  const isMarkLost = before.startsWith(BYTE_ORDER_MARK) && !after.startsWith(BYTE_ORDER_MARK);
  return isMarkLost ? `${BYTE_ORDER_MARK}${after}` : after;
}

function plannedText(name, args, before, { keepsMark = false } = {}) {
  const marked = (text) => (keepsMark ? withMarkOf(before || '', text) : text);
  const styled = (text) => (usesWindowsLineEnds(before) ? text.replaceAll(WINDOWS_LINE_END, '\n').replaceAll('\n', WINDOWS_LINE_END) : text);
  if (name === 'write_file') return before === null || args.overwrite ? marked(styled(args.content)) : null;
  if (before === null || (name !== 'edit_file' && name !== 'multi_edit')) return null;
  const after = (args.edits || [args]).reduce((text, edit) => (
    text === null ? null : exactlyEdited(text, { ...edit, old_text: styled(edit.old_text), new_text: styled(edit.new_text) })
  ), before);
  return after === null ? null : marked(after);
}

module.exports = { currentFile, hasUnshownLineEnds, isStillAsShown, plannedText, usesWindowsLineEnds };
