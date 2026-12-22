function pieceNode(piece) {
  const node = document.createElement('span');
  node.textContent = piece.text;
  if (piece.isHidden) node.className = 'hidden-code';
  return node;
}

function lineNode(pieces, kind = 'same') {
  const line = document.createElement('div');
  line.className = `line ${kind}`;
  line.append(...pieces.map(pieceNode));
  return line;
}

function foldedNode(count) {
  const line = document.createElement('div');
  line.className = 'line folded';
  line.textContent = count === 1 ? '1 line that stays the same' : `${count} lines that stay the same`;
  return line;
}
