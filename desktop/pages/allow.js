const READ_FIRST_MS = 900;
const END_SLACK_PIXELS = 4;
const byId = (id) => document.getElementById(id);
const content = byId('content');
const about = byId('about');
const unseen = new Set([about, content]);
let hasWaited = false;

function hasHiddenPiece(lines) {
  return lines.some((pieces) => pieces.some((piece) => piece.isHidden));
}

function placeText(request) {
  return request.place === '.' ? request.folder : `${request.place} (in ${request.folder})`;
}

function noteNode(text) {
  const note = document.createElement('p');
  note.className = 'warning';
  note.textContent = text;
  return note;
}

function isAtEnd(part) {
  return part.scrollTop + part.clientHeight >= part.scrollHeight - END_SLACK_PIXELS;
}

function refresh() {
  [...unseen].filter(isAtEnd).forEach((part) => unseen.delete(part));
  const hasSeenEnd = unseen.size === 0;
  byId('allow').disabled = !(hasWaited && hasSeenEnd);
  byId('status').textContent = hasSeenEnd ? '' : 'Scroll both parts to the end to allow this.';
}

async function answer(isAllowed) {
  const isTaken = await window.starfireAllow.answer(isAllowed);
  if (!isTaken) byId('status').textContent = 'Read it first, then press Allow once.';
}

function show(request) {
  const changed = request.diff || [];
  const lines = request.lines || changed.filter((line) => line.pieces).map((line) => line.pieces);
  byId('title').textContent = request.title;
  byId('place-label').textContent = request.kind === 'edit' ? 'File:' : 'Runs in the folder:';
  byId('place').textContent = placeText(request);
  byId('notes').append(...(request.notes || []).map(noteNode));
  byId('hidden-note').hidden = !hasHiddenPiece([...lines, ...(request.question || [])]);
  byId('letters-note').hidden = !request.hasUnusualLetters;
  byId('nothing-note').hidden = !request.hasNoVisibleChange;
  if (request.question) {
    byId('question').hidden = false;
    byId('question').append(...request.question.map((pieces) => lineNode(pieces)));
  }
  if (request.lines) content.append(...request.lines.map((pieces) => lineNode(pieces)));
  else content.append(...changed.map((line) => (line.kind === 'folded' ? foldedNode(line.count) : lineNode(line.pieces, line.kind))));
  [about, content].forEach((part) => part.addEventListener('scroll', refresh));
  window.addEventListener('resize', refresh);
  refresh();
  setTimeout(() => {
    hasWaited = true;
    refresh();
  }, READ_FIRST_MS);
}

byId('deny').addEventListener('click', () => answer(false));
byId('allow').addEventListener('click', () => answer(true));
window.addEventListener('keydown', (event) => { if (event.key === 'Escape') answer(false); });
window.starfireAllow.get().then(show).catch(() => answer(false));
