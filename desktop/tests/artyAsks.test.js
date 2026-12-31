const test = require('node:test');
const assert = require('node:assert/strict');
const { CARDS_APART_MS, createArtyAsks } = require('../src/artyAsks');
const { checkedMessage } = require('../src/artyMessages');
const { createArtyUses } = require('../src/artyUses');
const { WRONG_NUMBERS, WRONG_QUESTIONS } = require('./fixtures/wrongQuestions');
const { until } = require('./fixtures/artyRig');

let shift = 0;
const RIGHT = { type: 'ask', ask: 1, use: 'press', id: 1, title: 'Type into Notes', words: 'Type "hello"\nPress Enter', until: 45, read: [] };

async function build(t, { now = () => Date.now() + shift, openCard = async () => {} } = {}) {
  const sent = [];
  const cards = [];
  const send = (message) => { sent.push(message); return true; };
  const uses = createArtyUses({ send, sign: { show: async () => {}, hide() {} }, endProgram() {}, onEnd: (use) => asks.useEnded(use) });
  const card = {
    open: async (question, answer) => { cards.push({ question, answer, isUp: true }); await openCard(); },
    close: () => { cards.at(-1).isUp = false; },
  };
  const asks = createArtyAsks({ send, card, uses, now, refuseProgram: assert.fail });
  t.after(() => { asks.programGone(); uses.programGone(); });
  await uses.allow('press', 'until-stopped');
  sent.length = 0;
  const take = (message) => { const checked = checkedMessage(message); if (checked) asks.handleMessage(checked); };
  return { asks, uses, cards, sent, take, ask: (change = {}) => { shift += CARDS_APART_MS; take({ ...RIGHT, ...change }); } };
}

test('a yes counts once, for the open question only', async (t) => {
  const { ask, cards, sent } = await build(t);
  ask();
  assert.equal(cards[0].question.words, RIGHT.words);
  cards[0].answer(true);
  cards[0].answer(true);
  cards[0].answer(false);
  assert.deepEqual(sent, [{ type: 'answer', ask: 1, allowed: true }]);
  assert.equal(cards[0].isUp, false);
  ask({ ask: 2 });
  cards[0].answer(true);
  assert.equal(sent.length, 1);
  assert.equal(cards[1].isUp, true);
  cards[1].answer(false);
  assert.deepEqual(sent[1], { type: 'answer', ask: 2, allowed: false });
});

for (const [what, change] of Object.entries(WRONG_QUESTIONS)) {
  test(`${what} is answered with no and never shown`, async (t) => {
    const { ask, cards, sent } = await build(t);
    ask(change);
    assert.deepEqual(cards, []);
    assert.deepEqual(sent, [{ type: 'answer', ask: 1, allowed: false }]);
  });
}

test('a question whose number does not count up is not shown and not answered', async (t) => {
  const { ask, cards, sent } = await build(t);
  ask({ ask: 5 });
  cards[0].answer(true);
  for (const number of [...Object.values(WRONG_NUMBERS), 5, 4]) ask({ ask: number });
  assert.equal(cards.length, 1);
  assert.equal(sent.length, 1);
});

test('the longest title and words are shown, counted in whole characters', async (t) => {
  const { ask, cards } = await build(t);
  ask({ title: '\u{1f600}'.repeat(80), words: `${'\u{1f600}'.repeat(999)}\n`, until: 60 });
  assert.equal(cards.length, 1);
});

test('a second question while one is open is a no, and the first stays', async (t) => {
  const { ask, cards, sent } = await build(t);
  ask();
  ask();
  ask({ ask: 2 });
  assert.deepEqual(sent, [{ type: 'answer', ask: 2, allowed: false }]);
  assert.deepEqual([cards.length, cards[0].isUp], [1, true]);
});

test('a stop is a no before the program hears of the stop, and a question after it is a no', async (t) => {
  const { ask, uses, cards, sent } = await build(t);
  ask();
  uses.stop('press');
  assert.deepEqual(sent, [{ type: 'answer', ask: 1, allowed: false }, { type: 'stop', use: 'press', id: 1 }]);
  cards[0].answer(true);
  ask({ ask: 2 });
  uses.handleMessage({ type: 'stopped', use: 'press', id: 1 });
  ask({ ask: 3 });
  assert.deepEqual(sent.slice(2), [{ type: 'answer', ask: 2, allowed: false }, { type: 'answer', ask: 3, allowed: false }]);
  assert.equal(cards.length, 1);
});

test('a question that comes too soon is told to wait, and the same question later is shown', async (t) => {
  let clock = 0;
  const { ask, cards, sent } = await build(t, { now: () => clock });
  ask();
  clock = 200;
  cards[0].answer(false);
  ask({ ask: 2 });
  assert.deepEqual(sent, [{ type: 'answer', ask: 1, allowed: false }, { type: 'wait', ask: 2, seconds: 1 }]);
  assert.equal(cards.length, 1);
  clock = CARDS_APART_MS;
  ask({ ask: 3 });
  assert.equal(cards.length, 2);
});

test('a yes is a no when the use is over by then, also when nobody said so', async (t) => {
  const sent = [];
  const cards = [];
  let isAllowed = true;
  const asks = createArtyAsks({
    send: (message) => sent.push(message), uses: { isAllowed: () => isAllowed }, refuseProgram: assert.fail, card: { open: async (question, answer) => cards.push(answer), close() {} },
  });
  t.after(() => asks.programGone());
  asks.handleMessage(checkedMessage(RIGHT));
  isAllowed = false;
  cards[0](true);
  assert.deepEqual(sent, [{ type: 'answer', ask: 1, allowed: false }]);
});

test('no answer in time is a no, and a yes after the time is a no even when the timer is late', async (t) => {
  const real = await build(t);
  real.ask({ until: 1 });
  await until(() => real.sent.length === 1, 'the time is over');
  assert.deepEqual(real.sent, [{ type: 'answer', ask: 1, allowed: false }]);
  assert.equal(real.cards[0].isUp, false);
  let clock = 0;
  const late = await build(t, { now: () => clock });
  late.ask();
  clock = 45000;
  late.cards[0].answer(true);
  assert.deepEqual(late.sent, [{ type: 'answer', ask: 1, allowed: false }]);
});

test('a question that is taken back leaves the card, and a click after it does nothing', async (t) => {
  const { ask, take, cards, sent } = await build(t);
  ask();
  for (const number of [2, '1', undefined, null]) take({ type: 'withdraw', ask: number });
  assert.equal(cards[0].isUp, true);
  take({ type: 'withdraw', ask: 1 });
  assert.equal(cards[0].isUp, false);
  cards[0].answer(true);
  take({ type: 'withdraw', ask: 1 });
  assert.deepEqual(sent, []);
  ask({ ask: 2 });
  assert.equal(cards.length, 2);
});

test('a card that cannot be shown is a no', async (t) => {
  t.mock.method(console, 'error', () => {});
  const { ask, sent } = await build(t, { openCard: async () => { throw new Error('no window'); } });
  ask();
  await until(() => sent.length === 1, 'it is answered');
  assert.equal(sent[0].allowed, false);
});

test('a program that is gone takes its question with it, and the next one counts from the start', async (t) => {
  const { ask, asks, uses, cards, sent } = await build(t);
  ask({ ask: 9 });
  asks.programGone();
  assert.equal(cards[0].isUp, false);
  cards[0].answer(true);
  assert.deepEqual(sent, []);
  assert.equal(uses.isAllowed('press', 1), true);
  ask({ ask: 1 });
  assert.equal(cards.length, 2);
});
