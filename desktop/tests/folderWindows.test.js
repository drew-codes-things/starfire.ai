const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { createFolderWindows, ALLOW_CHANNELS, VIEWER_CHANNELS, READ_BEFORE_ALLOW_MS } = require('../src/folderWindows');
const { createFolderViewer } = require('../src/folderViewer');

const PAGES = '/app/pages';
const REQUEST = { kind: 'command', title: 'Run this command?', lines: [[{ text: 'ls', isHidden: false }]] };

function build({ answers = [], platform = 'linux' } = {}) {
  const made = [];
  const handlers = new Map();
  const opened = [];
  const boxes = [];
  const clock = { now: 1000 };
  class FakeWindow {
    constructor(options) {
      this.options = options;
      this.closed = [];
      this.webContents = { on() {}, setWindowOpenHandler() {} };
      made.push(this);
    }
    on(name, handler) { if (name === 'closed') this.closed.push(handler); }
    removeMenu() {}
    loadFile(file) { this.file = file; }
    destroy() { this.closed.forEach((handler) => handler()); }
  }
  const electron = {
    BrowserWindow: FakeWindow, ipcMain: { handle: (channel, handler) => handlers.set(channel, handler) }, shell: { openExternal: async (url) => opened.push(url) },
    dialog: { showMessageBox: async (options) => { boxes.push(options); return { response: answers.shift() ?? 0 }; }, showOpenDialog: async () => ({ canceled: true, filePaths: [] }) },
  };
  const folderWindows = createFolderWindows({ electron, pagesDir: PAGES, allowPreloadPath: '/app/preload-allow.js', viewerPreloadPath: '/app/preload-viewer.js', iconPath: '', getParent: () => null, platform, now: () => clock.now });
  folderWindows.register();
  const from = (window, page = 'allow.html') => ({ sender: window && window.webContents, senderFrame: { url: pathToFileURL(path.join(PAGES, page)).href, parent: null } });
  return { ...folderWindows, made, handlers, opened, boxes, clock, from, call: (channel, event, value) => handlers.get(channel)(event, value) };
}

test('the Allow window is a locked local page of its own', () => {
  const rig = build();
  rig.prompts.ask(REQUEST);
  const [window] = rig.made;
  assert.equal(window.file, path.join(PAGES, 'allow.html'));
  const preferences = window.options.webPreferences;
  assert.equal(preferences.preload, '/app/preload-allow.js');
  assert.equal(preferences.partition, 'local-pages');
  assert.equal(preferences.sandbox && preferences.contextIsolation && !preferences.nodeIntegration, true);
});

test('Allow counts only after the request was shown for a moment', async () => {
  const rig = build();
  const asked = rig.prompts.ask(REQUEST);
  const event = rig.from(rig.made[0]);
  assert.equal(rig.call(ALLOW_CHANNELS.answer, event, true), false);
  assert.deepEqual(rig.call(ALLOW_CHANNELS.get, event), REQUEST);
  assert.equal(rig.call(ALLOW_CHANNELS.answer, event, true), false);
  rig.clock.now += READ_BEFORE_ALLOW_MS;
  assert.equal(rig.call(ALLOW_CHANNELS.answer, event, true), true);
  assert.equal(await asked, true);
});

test('closing the window, closing everything or any other answer is a no', async () => {
  const rig = build();
  const closed = rig.prompts.ask(REQUEST);
  rig.made[0].destroy();
  assert.equal(await closed, false);
  const odd = rig.prompts.ask(REQUEST);
  rig.call(ALLOW_CHANNELS.get, rig.from(rig.made[1]));
  rig.clock.now += READ_BEFORE_ALLOW_MS;
  rig.call(ALLOW_CHANNELS.answer, rig.from(rig.made[1]), 'yes');
  assert.equal(await odd, false);
  const both = [rig.prompts.ask(REQUEST), rig.prompts.ask(REQUEST)];
  rig.prompts.closeAll();
  assert.deepEqual(await Promise.all(both), [false, false]);
});

test('requests are shown one at a time', async () => {
  const rig = build();
  const first = rig.prompts.ask(REQUEST);
  rig.prompts.ask({ ...REQUEST, title: 'second' });
  assert.equal(rig.made.length, 1);
  rig.call(ALLOW_CHANNELS.answer, rig.from(rig.made[0]), false);
  await first;
  assert.equal(rig.made.length, 2);
  assert.equal(rig.call(ALLOW_CHANNELS.get, rig.from(rig.made[1])).title, 'second');
});

test('no other window, page or frame can read or answer a request', () => {
  const rig = build();
  assert.throws(() => rig.call(ALLOW_CHANNELS.get, rig.from(undefined)), /Refused/);
  rig.prompts.ask(REQUEST);
  const good = rig.from(rig.made[0]);
  const bad = [
    { ...good, sender: {} }, { ...good, senderFrame: null }, { ...good, senderFrame: { ...good.senderFrame, parent: {} } },
    { ...good, senderFrame: { url: 'https://starfire.example.com/allow.html', parent: null } }, rig.from(rig.made[0], 'viewer.html'),
  ];
  for (const event of bad) {
    for (const channel of [...Object.values(ALLOW_CHANNELS), ...Object.values(VIEWER_CHANNELS)]) assert.throws(() => rig.call(channel, event, true), /Refused/);
  }
});

test('without ArtyCode only the page is opened or the command shown, and nothing is downloaded', async () => {
  const rig = build({ answers: [0, 1, 0, 3] });
  assert.equal(await rig.dialogs.offerWithoutHelper('/x'), false);
  assert.deepEqual(rig.opened, ['https://github.com/drew-codes-things/ArtyCode#install']);
  assert.equal(await rig.dialogs.offerWithoutHelper('/x'), false);
  assert.match(rig.boxes[2].detail, /install\.sh/);
  assert.equal(await rig.dialogs.offerWithoutHelper('/x'), false);
  assert.equal(rig.opened.length, 1);
  assert.equal(rig.made.length, 0);
});

test('the online warning starts on Cancel and names the folder and the model', async () => {
  const rig = build({ answers: [1, 0] });
  const about = { folder: '/work/app', model: 'far-model', connection: 'Far' };
  assert.equal(await rig.dialogs.confirmOnline(about), false);
  assert.equal(await rig.dialogs.confirmOnline(about), true);
  assert.equal(rig.boxes[0].defaultId, 1);
  assert.match(rig.boxes[0].detail, /\/work\/app.*far-model/);
});

test('opening a folder is asked with every note, and starts on Cancel', async () => {
  const rig = build({ answers: [1, 0] });
  const about = { folder: '/work/app', notes: ['There is no sandbox.', 'The server can read files.'] };
  assert.equal(await rig.dialogs.confirmFolder(about), false);
  assert.equal(await rig.dialogs.confirmFolder(about), true);
  assert.equal(rig.boxes[0].defaultId, 1);
  assert.match(rig.boxes[0].message, /\/work\/app/);
  assert.match(rig.boxes[0].detail, /no sandbox[^]*server can read/);
});

test('the viewer lists and reads files of the folder, never secrets, links or anything outside', (t) => {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), 'starfire-viewer-'));
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  const folder = path.join(base, 'project');
  fs.mkdirSync(path.join(folder, 'src'), { recursive: true });
  fs.writeFileSync(path.join(base, 'outside.txt'), 'x');
  fs.writeFileSync(path.join(folder, 'a.txt'), 'one\n\ttwo\u202e');
  fs.writeFileSync(path.join(folder, '.env'), 'made up');
  fs.writeFileSync(path.join(folder, 'picture'), Buffer.from([1, 0, 2]));
  fs.writeFileSync(path.join(folder, 'large'), 'x'.repeat(1024 * 1024 + 1));
  fs.symlinkSync(path.join(base, 'outside.txt'), path.join(folder, 'link'));
  const viewer = createFolderViewer(folder);
  const listed = viewer.list('.');
  assert.deepEqual(listed.entries.map((entry) => entry.name), ['src', 'a.txt', 'large', 'picture']);
  assert.equal(listed.leftOut, 2);
  assert.deepEqual(viewer.read('a.txt').lines[1], [{ text: '\ttwo', isHidden: false }, { text: '\\u202e', isHidden: true }]);
  for (const place of ['../outside.txt', 'link', '.env', 'picture', 'large', 'src', 'missing', null]) assert.equal(viewer.read(place).ok, false, String(place));
  for (const place of ['..', '/', 'a.txt', '.ssh']) assert.equal(viewer.list(place).ok, false, place);
});
