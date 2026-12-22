const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const PAGES = path.join(__dirname, '..', 'pages');
const REQUEST = { kind: 'command', title: 'Run this command?', place: 'src', folder: '/work/app', notes: ['There is no sandbox.'], lines: [[{ text: 'ls', isHidden: false }]] };

function element() {
  const node = {
    children: [], listeners: {}, textContent: '', scrollTop: 0, clientHeight: 100, scrollHeight: 100,
    append: (...added) => node.children.push(...added), addEventListener: (name, handler) => { node.listeners[name] = handler; },
  };
  return node;
}

async function openPage(request, heights = {}) {
  const nodes = new Map();
  const byId = (id) => {
    if (!nodes.has(id)) nodes.set(id, Object.assign(element(), { scrollHeight: heights[id] || 100 }));
    return nodes.get(id);
  };
  const timers = [];
  const window = { addEventListener() {}, starfireAllow: { get: async () => request, answer: async () => true } };
  const context = vm.createContext({ window, document: { getElementById: byId, createElement: element }, setTimeout: (action) => timers.push(action) });
  for (const file of ['folder-lines.js', 'allow.js']) vm.runInContext(fs.readFileSync(path.join(PAGES, file), 'utf8'), context);
  await new Promise(setImmediate);
  timers.forEach((action) => action());
  return byId;
}

test('the notes are shown, and the place has a label the model cannot write', async () => {
  const byId = await openPage(REQUEST);
  assert.deepEqual(byId('notes').children.map((note) => note.textContent), ['There is no sandbox.']);
  assert.equal(byId('place-label').textContent, 'Runs in the folder:');
  assert.equal(byId('place').textContent, 'src (in /work/app)');
  assert.equal(byId('allow').disabled, false);
});

test('Allow stays off until both the words about the request and the command were scrolled to their end', async () => {
  const byId = await openPage(REQUEST, { about: 500, content: 500 });
  assert.equal(byId('allow').disabled, true);
  byId('content').scrollTop = 400;
  byId('content').listeners.scroll();
  assert.equal(byId('allow').disabled, true);
  byId('about').scrollTop = 400;
  byId('about').listeners.scroll();
  assert.equal(byId('allow').disabled, false);
});

test('the words about the request can never push the command out of the window', () => {
  const css = fs.readFileSync(path.join(PAGES, 'folder.css'), 'utf8');
  assert.match(css, /#about \{[^}]*max-height: 50%;[^}]*overflow-y: auto/);
  assert.match(css, /#content \{ flex: 1 0 110px; \}/);
});
