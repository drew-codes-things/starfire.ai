const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { createArtyCard, CARD_CHANNELS } = require('../src/artyCard');
const { panelRig } = require('./fixtures/panelRig');

const ROOT = path.join(__dirname, '..');
const PAGE = 'arty-card.html';
const QUESTION = { ask: 1, use: 'press', id: 1, title: 'Type into Notes', words: 'Type "hello"', read: ['page'], endsAt: 45000 };

async function build(options = {}) {
  const rig = panelRig(options);
  const time = { now: 0 };
  const answers = [];
  const card = createArtyCard({ electron: rig.electron, pagesDir: rig.pagesDir, preloadPath: '/app/preload-card.js', iconPath: '', now: () => time.now, ...options });
  card.register();
  const open = async (question = QUESTION) => {
    await card.open(question, (isAllowed) => { answers.push(isAllowed); });
    return rig.windows.at(-1);
  };
  const press = (window, type, modifiers) => window.webContents.emit('input-event', {}, { type, modifiers });
  const get = () => rig.call(PAGE, CARD_CHANNELS.get);
  const answer = (isAllowed) => rig.call(PAGE, CARD_CHANNELS.answer, isAllowed);
  return { ...rig, card, time, answers, open, press, get, answer };
}

test('the card is a window of its own on top that never takes the keyboard by itself', async () => {
  const { open, get } = await build();
  const window = await open();
  assert.deepEqual([window.isUp, window.level, window.options.alwaysOnTop, window.options.show, window.options.webPreferences.sandbox], [true, 'screen-saver', true, false, true]);
  assert.equal(window.focus, undefined);
  assert.deepEqual(get(), { title: QUESTION.title, words: QUESTION.words, doing: 'using your mouse and keyboard', sources: ['page'], msLeft: 45000 });
});

test('a lost card says no at once and is destroyed only after its own event is over', async () => {
  for (const event of ['hide', 'minimize', 'unresponsive']) {
    const { card, windows, answers } = await build();
    await card.open(QUESTION, (isAllowed) => { answers.push(isAllowed); card.close(); });
    const [window] = windows;
    window.emit(event);
    assert.deepEqual([answers, window.isGone], [[false], false], event);
    await new Promise(setImmediate);
    assert.deepEqual([answers, window.isGone], [[false], true], event);
  }
});

test('on Linux the card is put on every desktop after it is shown, because X11 forgets it before', { skip: process.platform !== 'linux' }, async () => {
  const { open } = await build();
  assert.equal((await open()).stuckWhile.at(-1), 'shown');
});

test('a click counts from 0.8 seconds after the card can be read, not before', async () => {
  const { open, get, time, press, answer, answers } = await build();
  const window = await open();
  time.now = 5000;
  press(window, 'mouseDown');
  assert.equal(answer(true), false, 'the words were not read out yet');
  get();
  time.now = 5799;
  press(window, 'mouseDown');
  time.now = 9000;
  assert.equal(answer(true), false, 'pressed too early and let go later');
  press(window, 'mouseMove');
  assert.equal(answer(true), false, 'no press');
  press(window, 'mouseDown');
  assert.equal(answer(true), true);
  assert.deepEqual(answers, [true]);
  assert.equal(window.isGone, true);
});

test('a key counts only 0.8 seconds after the person put the focus there', async () => {
  const { open, get, time, press, answer, answers } = await build();
  const window = await open();
  get();
  window.emit('focus');
  time.now = 3000;
  press(window, 'rawKeyDown');
  assert.equal(answer(true), false, 'the focus came by itself with the window');
  window.emit('blur');
  window.emit('focus');
  time.now = 3799;
  press(window, 'rawKeyDown');
  assert.equal(answer(true), false, 'too soon after the focus');
  time.now = 3800;
  press(window, 'rawKeyDown', ['isAutoRepeat']);
  assert.equal(answer(true), false, 'a key that is held down');
  press(window, 'rawKeyDown');
  window.emit('blur');
  assert.equal(answer(true), false, 'the focus went away again');
  press(window, 'rawKeyDown');
  assert.equal(answer(true), false, 'no focus');
  assert.deepEqual(answers, []);
});

test('a click into the card puts the focus there, an early one does not', async () => {
  const { open, get, time, press, answer } = await build();
  const window = await open();
  get();
  time.now = 400;
  press(window, 'mouseDown');
  time.now = 2000;
  press(window, 'rawKeyDown');
  assert.equal(answer(true), false);
  press(window, 'mouseDown');
  assert.equal(answer('yes'), true, 'anything but true is a no');
});

test('a key after a click into the card counts', async () => {
  const { open, get, time, press, answer, answers } = await build();
  const window = await open();
  get();
  time.now = 1000;
  press(window, 'mouseDown');
  time.now = 1100;
  press(window, 'rawKeyDown');
  answer(true);
  assert.deepEqual(answers, [true]);
});

test('a card that is partly off the screen, or was just moved, takes no yes', async () => {
  const { open, get, time, press, answer } = await build();
  const window = await open();
  get();
  time.now = 1000;
  window.setBounds({ ...window.bounds, x: 1300 });
  time.now = 3000;
  press(window, 'mouseDown');
  assert.equal(answer(true), false);
  window.setBounds({ ...window.bounds, x: 500 });
  press(window, 'mouseDown');
  assert.equal(answer(true), false);
  time.now = 3800;
  press(window, 'mouseDown');
  assert.equal(answer(true), true);
});

test('no needs no wait, and a card that is closed, hidden, minimised, stuck or crashes is a no, once', async () => {
  const ways = [(window) => window.emit('closed'), (window) => window.emit('hide'), (window) => window.emit('minimize'), (window) => window.emit('unresponsive'), (window) => window.webContents.emit('render-process-gone')];
  for (const lose of ways) {
    const { open, answers } = await build();
    const window = await open();
    lose(window);
    lose(window);
    await new Promise(setImmediate);
    assert.deepEqual([answers, window.isGone], [[false], true]);
  }
  const { open, answer, answers } = await build();
  await open();
  assert.equal(answer(false), true);
  assert.deepEqual(answers, [false]);
});

test('taking the card away answers nothing and leaves nothing to click', async () => {
  const { card, open, answer, answers, call, windows } = await build();
  await open();
  card.close();
  assert.throws(() => answer(true), /Refused/);
  await open();
  assert.throws(() => call(PAGE, CARD_CHANNELS.answer, true, windows[0]), /Refused/);
  assert.deepEqual(answers, []);
});

test('a card taken away while it opens stays away', async () => {
  const { card, windows, answers } = await build();
  const opening = card.open(QUESTION, (isAllowed) => answers.push(isAllowed));
  card.close();
  await opening;
  assert.deepEqual([windows[0].isUp, windows[0].isGone, answers, card.bounds()], [false, true, [], []]);
});

test('only the card itself can read or answer', async () => {
  const { open, handlers, urlOf, answers } = await build();
  const window = await open();
  const own = { sender: window.webContents, senderFrame: { url: urlOf(PAGE), parent: null } };
  const others = [{ ...own, sender: {} }, { ...own, senderFrame: null }, { ...own, senderFrame: { ...own.senderFrame, parent: {} } }, { ...own, senderFrame: { url: urlOf('arty-told.html'), parent: null } }, { ...own, senderFrame: { url: `https://example.org/${PAGE}`, parent: null } }];
  for (const event of others) for (const channel of Object.values(CARD_CHANNELS)) assert.throws(() => handlers.get(channel)(event, false), /Refused/);
  assert.deepEqual(answers, []);
});

test('the card keeps clear of the sign, wherever that was put', async () => {
  const overlap = (one, other) => one.x < other.x + other.width && other.x < one.x + one.width && one.y < other.y + other.height && other.y < one.y + one.height;
  for (const sign of [{ x: 1004, y: 16 }, { x: 900, y: 300 }, { x: 16, y: 16 }]) {
    const bounds = { ...sign, width: 380, height: 190 };
    const { open } = await build({ getTaken: () => [bounds] });
    assert.equal(overlap((await open()).bounds, bounds), false, JSON.stringify(sign));
  }
});

class PageNode {
  constructor(more) { Object.assign(this, { listeners: {}, children: [], ownText: '', className: '', scrollTop: 0 }, more); }
  get textContent() { return this.ownText + this.children.map((child) => child.textContent).join(''); }
  set textContent(text) { this.children = []; this.ownText = text; }
  append(...nodes) { this.children.push(...nodes); }
  addEventListener(name, handler) { this.listeners[name] = handler; }
}

function openPage(request, { height = 100 } = {}) {
  const html = fs.readFileSync(path.join(ROOT, 'pages', PAGE), 'utf8');
  const nodes = new Map();
  const listeners = {};
  const answers = [];
  const timers = [];
  const document = {
    body: {},
    createElement: () => new PageNode(),
    getElementById: (id) => {
      assert.ok(html.includes(`id="${id}"`), id);
      if (!nodes.has(id)) nodes.set(id, new PageNode({ id, clientHeight: 100, scrollHeight: id === 'words' ? height : 100, focus() { document.activeElement = this; } }));
      return nodes.get(id);
    },
  };
  document.activeElement = document.body;
  const window = { addEventListener: (name, handler) => { listeners[name] = handler; }, starfireCard: { get: async () => request, answer: async (isAllowed) => { answers.push(isAllowed); return !isAllowed; } } };
  vm.runInNewContext(fs.readFileSync(path.join(ROOT, 'pages', 'arty-card.js'), 'utf8'), { window, document, setTimeout: (action) => timers.push(action), setInterval() {} });
  return { byId: document.getElementById, html, document, listeners, answers, runTimers: () => timers.forEach((action) => action()), settle: () => new Promise(setImmediate) };
}

const REQUEST = { title: 'Type into Notes', words: '<b>one</b>\ntwo', doing: 'using your mouse and keyboard', sources: [], msLeft: 45000 };

test('the page shows the title, the exact words, the use, what was read and the time left', async () => {
  const { byId, settle } = openPage({ ...REQUEST, sources: ['page', 'screen'] });
  await settle();
  assert.deepEqual([byId('title').textContent, byId('words').textContent], ['Type into Notes', '<b>one</b>\ntwo']);
  assert.match(byId('doing').textContent, /using your mouse and keyboard/);
  assert.match(byId('sources').textContent, /read a web page and your screen/);
  assert.match(byId('countdown').textContent, /45 s/);
  const clean = openPage(REQUEST);
  await clean.settle();
  assert.equal(clean.byId('sources').hidden, true);
  const silent = openPage({ ...REQUEST, sources: undefined });
  await silent.settle();
  assert.equal(silent.byId('sources').hidden, false);
  assert.match(silent.byId('sources').textContent, /did not say/);
});

function scrollTo(words, ...places) {
  for (const place of places) {
    words.scrollTop = place;
    words.listeners.scroll();
  }
}

async function shownWords(words) {
  const { byId, settle } = openPage({ ...REQUEST, words });
  await settle();
  const marks = [];
  const look = (node) => { if (/card-mark/.test(node.className)) marks.push(node.textContent); node.children.forEach(look); };
  look(byId('words'));
  return { marks, text: byId('words').textContent, lines: byId('words').children.length, note: byId('ends').hidden ? '' : byId('ends').textContent };
}

test('a newline and blanks at the end are drawn as marks, and Enter at the end is said in words', async () => {
  assert.deepEqual(await shownWords('one\n  two'), { marks: [], text: 'one\n  two', lines: 2, note: '' });
  const enter = await shownWords('rm -r x\n');
  assert.deepEqual([enter.marks, enter.lines], [['\\n'], 1]);
  assert.match(enter.note, /ends with Enter: this runs at once/);
  assert.deepEqual((await shownWords('ls\n\n')).marks, ['\\n', '\\n']);
  const blanks = await shownWords('ls \npwd  ');
  assert.deepEqual([blanks.marks, blanks.note], [['\\u0020', '\\u0020\\u0020'], '']);
  const both = await shownWords('ls\n  ');
  assert.deepEqual(both.marks, ['\\n', '\\u0020\\u0020']);
  assert.match(both.note, /ends with Enter/);
  assert.deepEqual((await shownWords(`ls${' '.repeat(90)}`)).marks, ['90 blanks']);
});

test('more than three empty lines in a row are shown as their count, also ones of blanks and at the end', async () => {
  assert.deepEqual(await shownWords('a\n\n\n\nb'), { marks: [], text: 'a\n\n\n\nb', lines: 5, note: '' });
  const many = await shownWords(`a${'\n'.repeat(300)}${' \n'.repeat(200)}rm -r x`);
  assert.deepEqual([many.marks, many.lines], [['499 empty lines'], 3]);
  const end = await shownWords(`a${'\n'.repeat(6)}`);
  assert.deepEqual([end.marks, end.lines], [['\\n', '5 empty lines'], 2]);
  assert.match(end.note, /ends with Enter/);
});

test('a jump to the end shows the next unseen part and does not count, and a new size starts over', async () => {
  const { byId, settle, runTimers, listeners } = openPage(REQUEST, { height: 500 });
  await settle();
  runTimers();
  const words = byId('words');
  scrollTo(words, 400);
  assert.equal(byId('allow').disabled, true);
  assert.ok(words.scrollTop > 0 && words.scrollTop <= 100, String(words.scrollTop));
  assert.match(byId('status').textContent, /^Scroll through all/);
  scrollTo(words, 100, 200);
  words.scrollTop = 0;
  listeners.resize();
  scrollTo(words, 300);
  assert.ok(words.scrollTop <= 100);
  scrollTo(words, 100, 200, 300, 400);
  assert.equal(byId('allow').disabled, false);
});

test('the title and each line stay in their own box and in the order of their letters', () => {
  const styles = fs.readFileSync(path.join(ROOT, 'pages', 'pages.css'), 'utf8');
  for (const rule of ['body.card h1', '.card-line']) {
    const [, body] = styles.split(`\n${rule} {`)[1].match(/^([^}]*)}/);
    for (const needed of ['overflow: hidden', 'unicode-bidi: isolate-override', 'direction: ltr', 'line-height']) assert.ok(body.includes(needed), `${rule} ${needed}`);
  }
  assert.match(styles, /\.told-lines p \{[^}]*overflow: hidden/);
  assert.match(styles, /\.told-lines span \{[^}]*unicode-bidi: isolate/);
});

test('Allow waits for the time and for the end of long words; Escape and Not now are a no', async () => {
  const { byId, settle, runTimers, listeners, answers } = openPage(REQUEST, { height: 500 });
  await settle();
  assert.equal(byId('allow').disabled, true);
  runTimers();
  assert.equal(byId('allow').disabled, true);
  scrollTo(byId('words'), 100, 200, 300);
  assert.equal(byId('allow').disabled, true);
  scrollTo(byId('words'), 400);
  assert.equal(byId('allow').disabled, false);
  listeners.keydown({ key: 'Enter' });
  assert.deepEqual(answers, []);
  listeners.keydown({ key: 'Escape' });
  byId('deny').listeners.click();
  assert.deepEqual(answers, [false, false]);
  byId('allow').listeners.click();
  await settle();
  assert.match(byId('status').textContent, /did not count/);
});

test('a screen reader hears what is asked, and the focus lands on the words and on no button', async () => {
  const { byId, html, document, listeners, settle } = openPage(REQUEST);
  await settle();
  assert.match(html, /role="alertdialog" aria-labelledby="title" aria-describedby="doing words sources"/);
  assert.doesNotMatch(html, /autofocus/);
  assert.ok(html.indexOf('id="deny"') < html.indexOf('id="allow"'));
  assert.equal(document.activeElement, document.body);
  listeners.focus();
  assert.equal(document.activeElement, byId('words'));
});

test('the card and the window with the words have their own small bridges, which ship with the app', () => {
  const { TOLD_CHANNELS } = require('../src/artyTold');
  const { build: { files } } = JSON.parse(fs.readFileSync(path.join(ROOT, 'package.json'), 'utf8'));
  for (const [name, known] of [['preload-card.js', CARD_CHANNELS], ['preload-told.js', TOLD_CHANNELS]]) {
    const channels = [...fs.readFileSync(path.join(ROOT, name), 'utf8').matchAll(/'(starfire[a-z-]*:[a-z-]+)'/g)].map((match) => match[1]);
    assert.deepEqual(channels.sort(), Object.values(known).sort());
    assert.ok(files.includes(name), name);
  }
});
