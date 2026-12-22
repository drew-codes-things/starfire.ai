const MAX_COMPARED_PAIRS = 4_000_000;
const CONTEXT_LINES = 3;

function commonStart(before, after) {
  let count = 0;
  while (count < before.length && count < after.length && before[count] === after[count]) count += 1;
  return count;
}

function commonEnd(before, after, start) {
  let count = 0;
  while (count < before.length - start && count < after.length - start
    && before[before.length - 1 - count] === after[after.length - 1 - count]) count += 1;
  return count;
}

function replaced(before, after) {
  return [...before.map((text) => ({ kind: 'removed', text })), ...after.map((text) => ({ kind: 'added', text }))];
}

function comparedMiddle(before, after) {
  if (before.length * after.length > MAX_COMPARED_PAIRS) return replaced(before, after);
  const width = after.length + 1;
  const lengths = new Uint32Array((before.length + 1) * width);
  for (let row = before.length - 1; row >= 0; row -= 1) {
    for (let column = after.length - 1; column >= 0; column -= 1) {
      lengths[row * width + column] = before[row] === after[column]
        ? lengths[(row + 1) * width + column + 1] + 1
        : Math.max(lengths[(row + 1) * width + column], lengths[row * width + column + 1]);
    }
  }
  const lines = [];
  let row = 0;
  let column = 0;
  while (row < before.length && column < after.length) {
    if (before[row] === after[column]) {
      lines.push({ kind: 'same', text: before[row] });
      row += 1;
      column += 1;
    } else if (lengths[(row + 1) * width + column] >= lengths[row * width + column + 1]) {
      lines.push({ kind: 'removed', text: before[row] });
      row += 1;
    } else {
      lines.push({ kind: 'added', text: after[column] });
      column += 1;
    }
  }
  return [...lines, ...replaced(before.slice(row), after.slice(column))];
}

function comparedLines(before, after) {
  const start = commonStart(before, after);
  const end = commonEnd(before, after, start);
  const same = (text) => ({ kind: 'same', text });
  return [
    ...before.slice(0, start).map(same),
    ...comparedMiddle(before.slice(start, before.length - end), after.slice(start, after.length - end)),
    ...before.slice(before.length - end).map(same),
  ];
}

function withFoldedContext(lines) {
  const isNearChange = new Uint8Array(lines.length);
  lines.forEach((line, index) => {
    if (line.kind === 'same') return;
    isNearChange.fill(1, Math.max(0, index - CONTEXT_LINES), index + CONTEXT_LINES + 1);
  });
  const folded = [];
  lines.forEach((line, index) => {
    if (isNearChange[index]) {
      folded.push(line);
      return;
    }
    const last = folded.at(-1);
    if (last && last.kind === 'folded') last.count += 1;
    else folded.push({ kind: 'folded', count: 1 });
  });
  return folded;
}

function lineDiff(oldText, newText) {
  const before = oldText === null ? [] : oldText.split('\n');
  return withFoldedContext(comparedLines(before, newText.split('\n')));
}

module.exports = { lineDiff };
