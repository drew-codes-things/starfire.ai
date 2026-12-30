'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const logic = require('../../static/artyboxContinueLogic.js');
const { CUT_OFF_NOTE, THINKING_ONLY_NOTE } = require('../../static/uiLogic.js');

const ADDRESS = 'https://artybox.example:8443/box';
const ORIGIN = 'https://artybox.example:8443';
const OFFER = logic.chatForArtyBox('Lighthouses', [{ role: 'user', content: 'hi' }]).offer;
const READY = { type: 'artybox.continue.ready', version: 1 };

function handOver({ opened = { closed: false }, address = ADDRESS, open = () => opened, offer = OFFER } = {}) {
  const posted = [];
  const timers = new Map();
  let hear = null;
  let nextTimer = 1;
  let wasOpened = null;
  if (opened) opened.postMessage = (...sent) => posted.push(sent);
  const page = {
    open: (...sent) => { wasOpened = sent; return open(); },
    addEventListener: (name, listener) => { hear = listener; }, removeEventListener: () => { hear = null; },
    setTimeout: (work, ms) => { timers.set(nextTimer, { work, ms }); return nextTimer++; },
    setInterval: (work, ms) => { timers.set(nextTimer, { work, ms }); return nextTimer++; },
    clearTimeout: id => timers.delete(id), clearInterval: id => timers.delete(id),
  };
  const outcome = logic.handOverToArtyBox({ page, address, offer });
  return {
    outcome, posted, timers, opened: () => wasOpened, isListening: () => hear !== null,
    say: (data, from = {}) => hear && hear({ source: opened, origin: ORIGIN, data, ...from }),
    pass: ms => [...timers.values()].filter(timer => timer.ms === ms).forEach(timer => timer.work()),
  };
}

test('the tab is opened at the address, with nothing about the chat in it and with its link to this page kept', () => {
  assert.deepEqual(handOver().opened(), [ADDRESS + '#continue', '_blank']);
});

test('the chat is sent once, only after ArtyBox says it is ready, and only to its own origin', async () => {
  const hand = handOver();
  assert.deepEqual(hand.posted, []);
  hand.say(READY);
  hand.say(READY);
  assert.deepEqual(hand.posted, [[OFFER, ORIGIN]]);
  hand.say({ type: 'artybox.continue.taken', version: 1 });
  assert.equal(await hand.outcome, 'taken');
  assert.deepEqual([hand.isListening(), hand.timers.size], [false, 0]);
});

for (const [name, letsOut, posted, outcome] of [
  ['lets some out', () => Promise.resolve(OFFER), [[OFFER, ORIGIN]], 'taken'],
  ['lets nothing out', () => Promise.resolve(null), [], 'empty'],
  ['does not answer', () => Promise.reject(new Error('offline')), [], 'unchecked'],
]) {
  test(`when the server ${name}, ArtyBox gets that and the page says so`, async () => {
    const offer = letsOut();
    const hand = handOver({ offer });
    hand.say(READY);
    await offer.catch(() => {});
    await new Promise(setImmediate);
    assert.deepEqual(hand.posted, posted);
    if (posted.length) hand.say({ type: 'artybox.continue.taken', version: 1 });
    assert.equal(await hand.outcome, outcome);
  });
}

test('a ready from another window, another origin or another version gets nothing', () => {
  const hand = handOver();
  hand.say(READY, { source: {} });
  hand.say(READY, { origin: 'https://artybox.example' });
  hand.say({ ...READY, version: 2 });
  hand.say(null);
  hand.say('ready');
  assert.deepEqual(hand.posted, []);
});

test('an answer that comes before the chat was sent counts for nothing', () => {
  const hand = handOver();
  hand.say({ type: 'artybox.continue.taken', version: 1 });
  assert.equal(hand.isListening(), true);
});

for (const [name, expected, act] of [
  ['refuses', 'refused', hand => { hand.say(READY); hand.say({ type: 'artybox.continue.refused', version: 1 }); }],
  ['never says it is ready', 'silent', hand => hand.pass(logic.ARTYBOX_READY_WAIT_MS)],
  ['never answers', 'unanswered', hand => { hand.say(READY); hand.pass(logic.ARTYBOX_ANSWER_WAIT_MS); }],
]) {
  test(`when ArtyBox ${name}, the page says honestly that it was not taken`, async () => {
    const hand = handOver();
    act(hand);
    const outcome = await hand.outcome;
    assert.equal(outcome, expected);
    assert.equal(logic.artyBoxOutcome(outcome).kind, 'error');
  });
}

test('a page waits two minutes for ArtyBox to be ready, and two minutes for its answer', async () => {
  const hand = handOver();
  const waits = () => [...hand.timers.values()].map(timer => timer.ms).filter(ms => ms !== 1000);
  assert.deepEqual(waits(), [120000]);
  hand.say(READY);
  assert.deepEqual(waits(), [120000]);
  hand.pass(120000);
  assert.equal(await hand.outcome, 'unanswered');
  assert.deepEqual([hand.isListening(), hand.timers.size, hand.posted.length], [false, 0, 1]);
});

test('a closed tab and a blocked tab are told apart', async () => {
  const opened = { closed: false };
  const hand = handOver({ opened });
  opened.closed = true;
  hand.pass(1000);
  assert.equal(await hand.outcome, 'closed');
  assert.equal(await handOver({ opened: null }).outcome, 'blocked');
});

test('an address that the browser cannot open is told instead of nothing happening', async () => {
  const cannotOpen = handOver({ address: 'https://%zz/' });
  assert.equal(await cannotOpen.outcome, 'unopenable');
  assert.equal(cannotOpen.opened(), null);
  assert.equal(await handOver({ open: () => { throw new SyntaxError('no'); } }).outcome, 'unopenable');
  assert.deepEqual([logic.artyBoxOutcome('unopenable').kind, /could not open/.test(logic.artyBoxOutcome('unopenable').text)], ['error', true]);
});

test('only the words that show in the chat are sent: no steps, files, system prompt, model or hidden file text', () => {
  const { offer } = logic.chatForArtyBox('T', [
    { role: 'system', content: 'hidden rules' },
    { role: 'user', content: 'see file: SECRET FILE TEXT', display: 'see file', files: ['a.txt'], attachments: ['i1'] },
    { role: 'assistant', content: 'done', model: 'm', endpointId: 'e', steps: 3, stepList: { steps: [{ label: 'Searched' }] }, sources: [{ text: 's' }] },
    { role: 'assistant', content: '  ' },
  ]);
  assert.deepEqual(offer, { type: 'artybox.continue.offer', version: 1, title: 'T',
    messages: [{ role: 'user', content: 'see file' }, { role: 'assistant', content: 'done' }] });
});

test('the notice of starfire about the length limit is not sent as words of the model', () => {
  const { offer, leftOut, shortened } = logic.chatForArtyBox('T', [
    { role: 'user', content: 'q' }, { role: 'assistant', content: 'half an answer' + CUT_OFF_NOTE },
    { role: 'user', content: 'again' + CUT_OFF_NOTE }, { role: 'assistant', content: THINKING_ONLY_NOTE },
  ]);
  assert.deepEqual(offer.messages, [{ role: 'user', content: 'q' }, { role: 'assistant', content: 'half an answer' },
    { role: 'user', content: 'again' + CUT_OFF_NOTE }]);
  assert.deepEqual([leftOut, shortened], [0, 0]);
});

test('a long chat keeps its newest messages within the limits and says what was left out', () => {
  const many = Array.from({ length: 80 }, (_, n) => ({ role: 'user', content: `m${n}` }));
  const short = logic.chatForArtyBox('x'.repeat(300), many);
  assert.deepEqual([short.offer.messages.length, short.offer.messages[0].content, short.leftOut, short.offer.title.length], [59, 'm21', 21, 120]);
  const long = logic.chatForArtyBox('t', Array.from({ length: 30 }, () => ({ role: 'user', content: '\u{1F600}'.repeat(10001) })));
  const sizes = long.offer.messages.map(message => message.content.length);
  assert.ok(sizes.every(size => size <= 20000) && sizes.reduce((sum, size) => sum + size, 0) <= 200000);
  assert.ok(long.offer.messages.every(message => message.content.isWellFormed()));
  assert.match(logic.artyBoxOutcome('taken', long).text, /left out.*cut short/);
});
