const test = require('node:test');
const assert = require('node:assert/strict');
const { checkedMessage } = require('../src/artyMessages');
const { createArtyTold, TOLD_CHANNELS } = require('../src/artyTold');
const { openToldPage } = require('./fixtures/toldPage');
const { panelRig } = require('./fixtures/panelRig');

const PAGE = 'arty-told.html';
const settle = () => new Promise(setImmediate);

function build({ isWanted = () => true, ...options } = {}) {
  const rig = panelRig(options);
  const time = { now: 0 };
  const told = createArtyTold({ electron: rig.electron, pagesDir: rig.pagesDir, preloadPath: '', iconPath: '', isWanted, now: () => time.now, ...options });
  told.register();
  const take = (message) => { const checked = checkedMessage(message); if (checked) told.handleMessage(checked); };
  const tell = (words, kind = 'note') => { time.now += 1000; take({ type: 'told', kind, words }); };
  return { ...rig, told, take, tell, time, lines: () => rig.call(PAGE, TOLD_CHANNELS.get).map(({ kind, words }) => [kind, words]) };
}

test('what was heard and answered is shown in one window that does not take the keyboard', async () => {
  const { tell, windows, lines } = build();
  tell('what time is it', 'heard');
  await settle();
  tell('ten past nine', 'answer');
  assert.equal(windows.length, 1);
  assert.deepEqual([windows[0].isUp, windows[0].focus, windows[0].options.webPreferences.sandbox, windows[0].sent], [true, undefined, true, [TOLD_CHANNELS.changed]]);
  assert.deepEqual(lines(), [['heard', 'what time is it'], ['answer', 'ten past nine']]);
});

test('switched off nothing is opened or kept', () => {
  const { tell, windows } = build({ isWanted: () => false });
  tell('secret');
  assert.equal(windows.length, 0);
});

test('wrong words are left out, unseen characters are shown as codes', async () => {
  const { tell, take, windows, lines, time } = build();
  for (const words of ['x'.repeat(2001), '', '  ', 7, undefined, ['x'], null]) tell(words);
  for (const kind of ['page', undefined, 'constructor', ['note']]) {
    time.now += 1000;
    take({ type: 'told', kind, words: 'x' });
  }
  assert.equal(windows.length, 0);
  tell('\u{1f600}'.repeat(2000));
  tell('a\u202eb\nc');
  await settle();
  assert.deepEqual(lines().map(([, words]) => words), ['\u{1f600}'.repeat(2000), 'a\\u202eb\nc']);
});

test('more than ten a second are dropped, and the oldest of many go', async () => {
  const { told, lines, time, tell } = build();
  for (let index = 0; index < 15; index += 1) told.handleMessage({ kind: 'note', words: `fast ${index}` });
  assert.equal(lines().length, 10);
  time.now = 999;
  told.handleMessage({ kind: 'note', words: 'still too fast' });
  assert.equal(lines().length, 10);
  for (let index = 0; index < 25; index += 1) tell(`slow ${index}`);
  assert.deepEqual([lines().length, lines()[0][1], lines().at(-1)[1]], [20, 'slow 5', 'slow 24']);
});

const overlap = (one, other) => one.x < other.x + other.width && other.x < one.x + one.width && one.y < other.y + other.height && other.y < one.y + one.height;

test('the window goes out of the way of the sign and the card, and hides when there is no room', async () => {
  const taken = [];
  const { tell, told, windows } = build({ getTaken: () => taken });
  tell('one');
  await settle();
  const home = windows[0].bounds;
  taken.push({ ...home });
  told.keepClear();
  assert.equal(overlap(windows[0].bounds, taken[0]), false);
  assert.equal(windows[0].isUp, true);
  taken[0] = { x: 0, y: 0, width: 1400, height: 900 };
  tell('two');
  assert.equal(windows[0].isUp, false);
  taken.pop();
  told.keepClear();
  assert.equal(windows[0].isUp, true);
});

test('a window that something else keeps pushing over the card is hidden and not fought over', async () => {
  const taken = [];
  const { tell, told, windows } = build({ getTaken: () => taken });
  tell('one');
  await settle();
  const home = windows[0].bounds;
  taken.push({ ...home });
  let pushes = 0;
  windows[0].setBounds = () => { pushes += 1; windows[0].emit('move'); };
  told.keepClear();
  assert.equal(pushes, 1);
  assert.equal(windows[0].isUp, false);
});

test('Hide closes it until there is something new, without the old words', async () => {
  const { tell, windows, call, lines } = build();
  tell('one');
  await settle();
  call(PAGE, TOLD_CHANNELS.hide);
  assert.equal(windows[0].isGone, true);
  tell('two');
  await settle();
  assert.deepEqual([windows.length, lines()], [2, [['note', 'two']]]);
});

test('on Linux the window is put on every desktop after it is shown, because X11 forgets it before', { skip: process.platform !== 'linux' }, async () => {
  const { tell, windows } = build();
  tell('one');
  await new Promise(setImmediate);
  assert.equal(windows[0].stuckWhile.at(-1), 'shown');
});

test('only the window itself reads the words', async () => {
  const { tell, handlers, windows, urlOf } = build();
  tell('one');
  for (const senderFrame of [null, { url: urlOf('settings.html'), parent: null }, { url: 'https://example.org/arty-told.html', parent: null }, { url: urlOf(PAGE), parent: {} }]) {
    assert.throws(() => handlers.get(TOLD_CHANNELS.get)({ sender: windows[0].webContents, senderFrame }), /Refused/);
  }
  assert.throws(() => handlers.get(TOLD_CHANNELS.get)({ sender: {}, senderFrame: { url: urlOf(PAGE), parent: null } }), /Refused/);
});

test('an answer that comes sentence by sentence stays one line, until something else is said or the answer is over', async () => {
  const { tell, told, lines } = build();
  tell('what time is it', 'heard');
  for (const sentence of ['It is ten past nine.', 'You have a call at ten.']) tell(sentence, 'answer');
  tell('and then', 'heard');
  tell('Nothing.', 'answer');
  told.answerEnded();
  tell('It is a cat.', 'answer');
  tell('one');
  tell('two');
  assert.deepEqual(lines(), [['heard', 'what time is it'], ['answer', 'It is ten past nine. You have a call at ten.'], ['heard', 'and then'], ['answer', 'Nothing.'], ['answer', 'It is a cat.'], ['note', 'one'], ['note', 'two']]);
});

test('a long answer keeps its beginning, and one without an end does not grow in one line for ever', async () => {
  const { tell, lines } = build();
  for (let index = 0; index < 30; index += 1) tell(`Sentence ${index}.`, 'answer');
  assert.equal(lines().length, 1);
  assert.match(lines()[0][1], /^Sentence 0\. .* Sentence 29\.$/);
  for (let index = 0; index < 300; index += 1) tell('x'.repeat(2000), 'answer');
  assert.equal(lines().length, 20);
  assert.ok(lines().every(([, words]) => words.length <= 20000));
});

test('the page adds a sentence to the line that is there, and drops the lines that are gone', async () => {
  const page = await openToldPage([{ number: 1, kind: 'heard', words: 'what time is it' }, { number: 2, kind: 'answer', words: 'It is ten past nine.' }]);
  const [, answer] = page.nodes();
  await page.change([{ number: 2, kind: 'answer', words: 'It is ten past nine. You have a call at ten.' }, { number: 3, kind: 'note', words: 'one' }]);
  assert.deepEqual(page.texts(), ['Arty: It is ten past nine. You have a call at ten.', 'Note: one']);
  assert.equal(page.nodes()[0], answer);
});
