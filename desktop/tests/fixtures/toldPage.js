const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SCRIPT = path.join(__dirname, '..', '..', 'pages', 'arty-told.js');

function element() {
  const node = {
    children: [], textContent: '', scrollTop: 0, scrollHeight: 100, addEventListener() {},
    append: (...added) => added.forEach((child) => { child.parent = node; node.children.push(child); }),
    remove: () => node.parent.children.splice(node.parent.children.indexOf(node), 1),
  };
  Object.defineProperty(node, 'firstElementChild', { get: () => node.children[0] });
  return node;
}

async function openToldPage(firstLines) {
  let lines = firstLines;
  let changed = null;
  const list = element();
  const document = { getElementById: (id) => (id === 'lines' ? list : element()), createElement: element };
  const starfireTold = { get: async () => lines, hide() {}, onChanged: (action) => { changed = action; } };
  vm.runInNewContext(fs.readFileSync(SCRIPT, 'utf8'), { window: { starfireTold }, document });
  await new Promise(setImmediate);
  return {
    nodes: () => [...list.children],
    texts: () => list.children.map((line) => line.children.map(({ textContent }) => textContent).join('')),
    change: async (next) => { lines = next; await changed(); },
  };
}

module.exports = { openToldPage };
