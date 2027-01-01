'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const inspector = require('node:inspector');
const { pathToFileURL } = require('node:url');
const logic = require('../../static/replyStepsLogic.js');
const { newPage, PageElement } = require('./page_scripts.js');

const STEP = { id: 1, kind: 'search', label: 'Searched the web', state: 'done', start_ms: 0, ms: 1200, detail: 'lighthouse' };

function listAt(clock) {
  return logic.createStepList({ now: () => clock.now });
}

test('a step seen before takes the place of the earlier one', () => {
  const list = listAt({ now: 0 });
  list.take({ step: { ...STEP, state: 'running', ms: null, label: 'Searching the web' }, ms: 1 });
  list.take({ step: STEP, ms: 2 });
  assert.deepEqual(list.steps().map(step => step.label), ['Searched the web']);
});

test('a whole list takes the place of everything before it', () => {
  const list = listAt({ now: 0 });
  list.take({ step: { ...STEP, id: 7 }, ms: 1 });
  list.take({ steps: { steps: [STEP], ms: 14000 } });
  assert.deepEqual([list.steps().map(step => step.id), list.record().ms], [[1], 14000]);
});

test('a reply stopped half way keeps its open step as stopped, with the time it took', () => {
  const clock = { now: 1000 };
  const list = listAt(clock);
  list.take({ step: { ...STEP, state: 'running', ms: null, start_ms: 500 }, ms: 500 });
  clock.now = 4000;
  const kept = list.record();
  assert.deepEqual([kept.ms, kept.steps[0].state, kept.steps[0].ms], [3000, 'stopped', 2500]);
});

test('the running line names the step that runs now', () => {
  const thinking = { ...STEP, kind: 'thinking', label: 'Thinking about your message', state: 'running' };
  const searching = { ...STEP, id: 2, label: 'Searching the web', state: 'running' };
  const asking = { ...STEP, id: 3, kind: 'computer', label: 'Running a command', state: 'waiting' };
  assert.equal(logic.runningStepText([thinking]), 'Thinking...');
  assert.equal(logic.runningStepText([{ ...thinking, state: 'done' }, searching]), 'Searching the web');
  assert.equal(logic.runningStepText([searching, { ...STEP, id: 4 }]), 'Searching the web');
  assert.equal(logic.runningStepText([asking]), 'Running a command, waiting for you');
});

const JOINED = { id: 60, kind: 'other', label: '3 more steps', state: 'running', start_ms: 5, ms: null,
  now: { kind: 'search', label: 'Searching the web' } };

function lineAfter(...steps) {
  const list = listAt({ now: 0 });
  list.take({ steps: { steps, ms: 1 } });
  return logic.runningStepText(list.steps());
}

test('past sixty steps the running line names the newest step that runs and not how many more there are', () => {
  const reading = { ...STEP, id: 59, kind: 'read', label: 'Reading a page', state: 'running', ms: null };
  assert.equal(lineAfter(reading, JOINED), 'Searching the web');
  assert.equal(lineAfter(reading, { ...JOINED, state: 'waiting' }), 'Searching the web, waiting for you');
  assert.equal(lineAfter({ ...JOINED, now: { kind: 'thinking', label: 'Thinking about what came back' } }), 'Thinking...');
  assert.equal(lineAfter(reading, { ...JOINED, state: 'done', now: undefined }), 'Reading a page');
});

test('a running step named in a wrong shape is left out', () => {
  for (const now of [null, 5, 'x', {}, { label: 7 }]) assert.equal('now' in logic.usableStep({ ...JOINED, now }), false);
});

test('past sixty steps the panel shows the step that runs under how many more there are', () => {
  const page = newPage();
  page.load('replyStepsLogic.js', 'replySteps.js');
  assert.deepEqual(page.stepNode(page.usableStep(JOINED)).texts(), ['3 more steps', 'running', 'Searching the web']);
});

test('a reply stopped past sixty steps no longer names a step that runs', () => {
  const list = listAt({ now: 0 });
  list.take({ steps: { steps: [{ ...JOINED, emptied: 2 }], ms: 9 } });
  assert.deepEqual(list.record().steps.map(step => [step.state, 'now' in step, 'emptied' in step]), [['stopped', false, false]]);
});

const rowsOf = (...steps) => logic.stepRows(logic.usableSteps({ steps }).steps).map(({ label, state, ms }) => [label, state, ms]);
const THOUGHT = { id: 1, kind: 'thinking', label: 'Thinking', state: 'done', start_ms: 0, ms: 1200 };

test('steps in a row with the same words and nothing to open are one row with their seconds added up', () => {
  assert.deepEqual(rowsOf(THOUGHT, { ...THOUGHT, id: 2, ms: 2300 }, { ...THOUGHT, id: 3, state: 'running', ms: null }), [['Thinking', 'running', 3500]]);
  assert.deepEqual(rowsOf({ ...THOUGHT, ms: null }, { ...THOUGHT, id: 2, ms: null }), [['Thinking', 'done', null]]);
});

test('steps with other words, an own ending or something to open keep their own row', () => {
  const pages = [{ url: 'https://sea.example/' }];
  for (const other of [{ label: 'Writing' }, { detail: 'x' }, { state: 'failed' }, { results: 2 }, { pages }]) {
    assert.equal(rowsOf(THOUGHT, { ...THOUGHT, id: 2, ...other }).length, 2, JSON.stringify(other));
  }
  assert.equal(rowsOf({ ...THOUGHT, pages }, { ...THOUGHT, id: 2, pages }).length, 2);
  assert.equal(rowsOf(THOUGHT, { ...THOUGHT, id: 2, label: 'Writing' }, { ...THOUGHT, id: 3 }).length, 3);
});

test('joined rows say how many times, failed ones like those that worked, and a step in a joined step stays apart', () => {
  const facts = (...steps) => logic.stepRows(logic.usableSteps({ steps }).steps).map(logic.stepFactsText);
  for (const state of ['done', 'failed']) {
    assert.deepEqual(facts({ ...THOUGHT, state }, { ...THOUGHT, id: 2, state }, { ...THOUGHT, id: 3, state, ms: 100 }), ['3 times · 3s']);
  }
  assert.deepEqual(facts(THOUGHT), ['1s']);
  for (const [first, second] of [[JOINED, { ...JOINED, id: 61, now: undefined }], [{ ...JOINED, now: undefined }, { ...JOINED, id: 61 }]]) {
    assert.equal(rowsOf(first, second).length, 2);
  }
});

test('a failed step says once that it did not work', () => {
  const label = (text, state = 'failed') => logic.stepLabelText({ label: text, state });
  assert.equal(label('Reading a page'), "Reading a page didn't work");
  for (const said of ["Reading a page didn't work", 'Reading a page didn\u2019t work', 'Reading did not work', 'Reading failed']) assert.equal(label(said), said);
  assert.equal(label('Reading a page', 'done'), 'Reading a page');
  const page = newPage();
  page.load('replyStepsLogic.js', 'replySteps.js');
  assert.deepEqual(page.stepNode(page.usableStep({ ...STEP, state: 'failed', label: 'Reading a page', detail: '' })).texts(), ["Reading a page didn't work", '1s']);
});

test('a step says its results and its whole seconds together', () => {
  assert.deepEqual([{ results: 2, ms: 2100 }, { results: 1, ms: 100 }, { ms: 65000 }, { ms: null }].map(logic.stepFactsText), ['2 results · 2s', '1 result', '1m 5s', '']);
});

test('the running line has nothing new to say while no step runs', () => {
  for (const steps of [[], [STEP], [{ ...STEP, state: 'failed' }]]) assert.equal(logic.runningStepText(steps), '');
});

test('a reply without any step keeps none', () => assert.equal(listAt({ now: 0 }).record(), null));

test('a rejoined reply counts on from when it began', () => {
  const clock = { now: 50000 };
  const list = logic.createStepList({ now: () => clock.now, earlierMs: 9000 });
  clock.now += 1000;
  assert.equal(list.elapsed(), 10000);
});

test('a link opens only on http and https, and its host comes from the address itself', () => {
  for (const url of ['javascript:alert(1)', 'data:text/html,x', 'file:///x', 'not an address', undefined, 4]) {
    assert.equal(logic.stepLink({ url, title: 'x' }), null);
  }
  const step = logic.usableStep({ ...STEP, pages: [{ site: 'bank.example', title: 'Bank', url: 'https://other.example/x' }, { url: 'javascript:1' }] });
  assert.deepEqual(step.pages, [{ site: 'other.example', title: 'Bank', url: 'https://other.example/x' }]);
});

test('saved steps in a wrong shape are left out instead of breaking the chat', () => {
  for (const raw of [undefined, null, 5, {}, { steps: 'x' }, { steps: [null, 3, { label: 'no id' }] }]) {
    assert.deepEqual(logic.usableSteps(raw).steps, []);
  }
  assert.equal(logic.usableStep({ id: 1, state: 'toString', label: 5 }).state, 'done');
});

test('the finished line says how long the reply took', () => {
  assert.deepEqual([200, 14200, 65000].map(logic.thoughtForText), ['Thought for 1s', 'Thought for 14s', 'Thought for 1m 5s']);
});

test('a step in a folder shows only that it was done or not, never the command', () => {
  const list = listAt({ now: 0 });
  ['Run deploy --token=abc (not done)', 'Read a.txt (done)', 'a note'].forEach(text => list.takeFolderStep(text));
  assert.deepEqual(list.steps().map(step => step.state), ['failed', 'done']);
  assert.doesNotMatch(JSON.stringify(list.steps()), /token|a\.txt/);
});

test('the finished line says how many steps did not work, also one that was refused', () => {
  const ended = (...states) => logic.finishedLineText(states.map((state, id) => ({ ...STEP, id, state })), 14000);
  assert.equal(ended('done', 'stopped'), 'Thought for 14s');
  assert.equal(ended('done', 'failed'), "Thought for 14s \u00b7 1 step didn't work");
  assert.equal(ended('refused', 'done', 'failed'), "Thought for 14s \u00b7 2 steps didn't work");
});

test('a step that stands for more or for no failures of its own is counted so', () => {
  const { steps } = logic.usableSteps({ steps: [{ ...STEP, state: 'failed' }, { ...STEP, id: 2, state: 'failed', unworked: 0 }, { ...STEP, id: 3, unworked: 4 }] });
  assert.equal(logic.finishedLineText(steps, 14000), "Thought for 14s \u00b7 5 steps didn't work");
});

test('what a tool or a folder said is shown with its own step and never kept', () => {
  const list = listAt({ now: 0 });
  list.take({ step: { ...STEP, id: 1 } });
  list.startTool();
  for (const step of [{ ...STEP, id: 2, state: 'failed' }, { ...STEP, id: 3, kind: 'read', state: 'failed' }]) list.take({ step });
  list.endTool('no luck');
  list.startTool();
  list.take({ step: { ...STEP, id: 4 } });
  list.endTool('');
  assert.equal(list.takeFolderStep('Read a.txt (done)'), true);
  assert.equal(list.takeFolderStep('Waiting for you'), false);
  assert.deepEqual(list.withWhatWasSaid(list.steps()).map(step => step.said), [undefined, ['no luck'], undefined, undefined, ['Read a.txt']]);
  assert.doesNotMatch(JSON.stringify(list.record()), /no luck|a\.txt/);
});

test('past sixty steps the reasons of the joined ones stand together', () => {
  const list = listAt({ now: 0 });
  for (let id = 1; id <= 59; id += 1) list.take({ step: { ...STEP, id } });
  for (const reason of ['first', 'second']) {
    list.startTool();
    list.take({ step: { ...STEP, id: 60, label: 'more steps' } });
    list.endTool(reason);
  }
  assert.deepEqual(list.withWhatWasSaid(list.steps()).at(-1).said, ['first', 'second']);
});

test('steps that said something else keep their own row, and the panel shows the words as text', () => {
  const failed = said => ({ ...STEP, state: 'failed', said });
  assert.equal(logic.stepRows([failed(['a']), failed(['b'])]).length, 2);
  assert.equal(logic.stepRows([failed(['a']), failed(['a'])]).length, 1);
  const page = newPage();
  page.load('replyStepsLogic.js', 'replySteps.js');
  assert.ok(page.stepNode(failed(['<b>no</b>'])).texts().includes('<b>no</b>'));
});

test('the page asks for the steps, and never sends saved steps back to a model', async () => {
  const page = newPage({ $: () => new PageElement() });
  page.load('chatSend.js');
  let sent = null;
  Object.assign(page, {
    crypto: {}, newTurnId: () => 't1', clearFollowUps() {}, showArtyWait() {}, isFolderOpenHere: () => false,
    desktopScreenOffered: async () => false, desktopBrowserOffered: async () => false, desktopControlForThisChat: async () => ({}),
    appendMessageRow: () => ({ content: {}, row: { classList: { add() {} } }, actions: {} }), addActionButtons() {},
    persistSession: async () => {}, beginTurn: () => ({ turnId: 't1', stopped: false }), sideChatContext: (side, list) => list,
    chatOptions: () => ({}), modelHasOwnTools: () => false, enabledMcpServers: [], enabledBuiltinTools: [], switchedOnToolsField: () => ({}),
    composerHoldsUntrustedText: false, composerUndoHoldsUntrustedText: false, sentSeconds: () => null,
    withAnswersTold: list => list, withoutCutOffNote: text => text,
    messages: [{ role: 'user', content: 'q' }, { role: 'assistant', content: 'a', stepList: { ms: 1, steps: [STEP] } }],
    streamReply: ({ open }) => open(null), fetch: async (url, options) => { sent = JSON.parse(options.body); },
  });
  await page.sendWhileBusy('next', { id: 'm', endpoint_id: 'e' }, {});
  assert.equal(sent.show_steps, true);
  assert.doesNotMatch(JSON.stringify(sent.messages), /lighthouse/);
});

test('a reply found running shows the time the server says it has been going', () => {
  const page = newPage({ $: () => new PageElement(), messages: [{ role: 'user', content: 'q' }] });
  page.load('replyFollow.js', 'chatSend.js');
  let asked = null;
  Object.assign(page, { beginTurn: () => ({}), currentModel: () => null, autoModelEntry: () => null, streamReply: sent => { asked = sent; } });
  page.followSession({ running_reply: { id: 'r1', reply_index: 1 }, running_reply_ms: 2500 });
  assert.equal(asked.earlierMs, 2500);
});

test('a joined reply starts its line at the time it was given', async () => {
  const given = [];
  const page = newPage({ $: () => new PageElement(), showTypingIndicator: () => ({ remove() {} }), modelDisplayName: () => 'm' });
  page.load('chatSend.js');
  page.showLiveSteps = (output, index, earlierMs) => { given.push([index, earlierMs]); throw new Error('far enough'); };
  await assert.rejects(page.streamReply({ turn: {}, model: {}, aiIdx: 1, earlierMs: 2500 }), /far enough/);
  assert.deepEqual(given, [[1, 2500]]);
});

const going = (id, label, more = {}) => ({ id, kind: 'search', label, state: 'running', start_ms: 0, ms: null, ...more });
const SEARCHING = going(1, 'Searching the web', { detail: 'lighthouse' });
const EMPTIED = { id: 1, kind: 'search', state: 'running', start_ms: 0, ms: null };

function artyTextsAt(...moments) {
  let line = logic.plainStepLine(0);
  return moments.map(([now, ...steps]) => {
    line = logic.nextStepLine(line, logic.usableSteps({ steps }).steps, now);
    return line.text;
  });
}

const artyText = (...steps) => artyTextsAt([10000, ...steps])[0];

test('with Arty the line names the newest running step, or a waiting one that is the last', () => {
  const asking = going(2, 'Waiting for your OK', { state: 'waiting' });
  assert.equal(artyText(), 'Thinking...');
  assert.equal(artyText(STEP), 'Thinking...');
  assert.equal(artyText(SEARCHING, going(2, 'Reading a page'), { ...STEP, id: 3 }), 'Reading a page...');
  assert.equal(artyText(SEARCHING, asking), 'Waiting for your OK...');
  assert.equal(artyText(SEARCHING, asking, { ...STEP, id: 3 }), 'Searching the web...');
  assert.equal(artyText(asking, { ...STEP, id: 3 }), 'Thinking...');
  assert.equal(artyText(going(1, 'Thinking about your message', { kind: 'thinking' })), 'Thinking about your message...');
  assert.equal(artyText({ ...EMPTIED, kind: 'thinking' }), 'Thinking...');
  assert.equal(artyText({ ...JOINED, now: { kind: 'thinking', label: 'Thinking about what came back' } }), 'Thinking about what came back...');
  assert.equal(artyText(SEARCHING, { ...JOINED, now: { kind: 'read', label: 'Reading a page' } }), 'Reading a page...');
});

test('with Arty a label stays for 0.7 seconds, and then the newest one comes', () => {
  const searched = { ...SEARCHING, label: 'Searched the web', state: 'done' };
  assert.deepEqual(artyTextsAt([1000, SEARCHING], [1100, searched, going(2, 'Reading a page')], [1699, searched, going(3, 'Checking the answer')],
    [1700, searched, going(3, 'Checking the answer')]),
  ['Searching the web...', 'Searching the web...', 'Searching the web...', 'Checking the answer...']);
  assert.deepEqual(artyTextsAt([1000, SEARCHING], [1100, searched], [1700, searched]), ['Searching the web...', 'Searching the web...', 'Thinking...']);
});

test('with Arty words that were taken back leave the line at once', () => {
  const plain = { ...EMPTIED, label: 'Search' };
  for (const emptied of [EMPTIED, plain]) {
    assert.deepEqual(artyTextsAt([1000, SEARCHING], [1001, emptied]), ['Searching the web...', 'Search...']);
    assert.deepEqual(artyTextsAt([1000, SEARCHING], [1001, { ...emptied, state: 'done' }, going(2, 'Reading a page')]), ['Searching the web...', 'Reading a page...']);
  }
  assert.deepEqual(artyTextsAt([1000, SEARCHING], [1001]), ['Searching the web...', 'Thinking...']);
  assert.deepEqual(artyTextsAt([1000, JOINED], [1001, { ...JOINED, now: { kind: 'search', label: 'Search' } }]), ['Searching the web...', 'Search...']);
  assert.deepEqual(artyTextsAt([1000, JOINED], [1001, { ...JOINED, state: 'done', now: undefined }]), ['Searching the web...', 'Thinking...']);
});

test('with Arty words taken back past sixty steps leave at once, also while the next step runs', () => {
  const reading = { ...JOINED, now: { kind: 'read', label: 'Reading a page' } };
  assert.deepEqual(artyTextsAt([1000, JOINED], [1001, reading], [1002, { ...reading, emptied: 1 }]),
    ['Searching the web...', 'Searching the web...', 'Reading a page...']);
  assert.deepEqual(artyTextsAt([1000, { ...JOINED, emptied: 1 }], [1001, { ...reading, emptied: 1 }], [1700, { ...reading, emptied: 1 }]),
    ['Searching the web...', 'Searching the web...', 'Reading a page...']);
});

test('with Arty a label told again keeps the time it began', () => {
  assert.deepEqual(artyTextsAt([1000, SEARCHING], [1600, { ...SEARCHING, results: 1 }], [1700, { ...SEARCHING, state: 'done' }, going(2, 'Reading a page')]),
    ['Searching the web...', 'Searching the web...', 'Reading a page...']);
});

test('a step without words shows the plain word for its kind', () => {
  assert.equal(logic.usableStep(EMPTIED).label, 'Search');
  assert.equal(logic.usableStep({ ...EMPTIED, kind: 'constructor' }).label, 'Step');
});

test('with Arty a label nobody can see becomes the plain word, and turning marks are left out', () => {
  for (const unseen of ['\u200b\u200b', '\u202e\u2066', '\u2800', '\u3164', ' \n\t', '\u0301', '\u{E0041}']) {
    assert.equal(artyText(going(1, unseen)), 'Search...', JSON.stringify(unseen));
  }
  assert.equal(artyText(going(1, '\u202eReading\u200f\n a \u2067page')), 'Reading a page...');
  assert.equal(artyText(going(1, '\u05d7\u05d9\u05e4\u05d5\u05e9')), '\u05d7\u05d9\u05e4\u05d5\u05e9...');
  assert.ok(artyText(going(1, 'w'.repeat(5000))).length < 200);
});

function liveLine({ isArty = () => true } = {}) {
  const clock = { now: 0 };
  const timers = new Map();
  let lastTimer = 0;
  const start = kind => (run, ms) => { timers.set(lastTimer += 1, { kind, run, ms }); return lastTimer; };
  const stop = timer => timers.delete(timer);
  const page = newPage({ performance: { now: () => clock.now }, setTimeout: start('once'), clearTimeout: stop, setInterval: start('clock'), clearInterval: stop });
  page.load('replyStepsLogic.js', 'replySteps.js');
  const live = page.showLiveSteps(page.output, 1, 3000, isArty);
  const [button] = page.output.childNodes;
  button.closest = () => null;
  button.isConnected = true;
  const [words, seconds] = button.childNodes;
  const waiting = () => [...timers].filter(([, { kind }]) => kind === 'once');
  return {
    live, clock, button, words, seconds, timers, waiting,
    fire() { for (const [timer, { run }] of waiting()) { timers.delete(timer); run(); } },
    tick() { for (const { kind, run } of [...timers.values()]) if (kind === 'clock') run(); },
  };
}

test('the line of Arty changes when the first label has stood long enough, without a new event', () => {
  const { live, clock, words, seconds, waiting, fire } = liveLine();
  assert.deepEqual([words.textContent, seconds.textContent, seconds.attributes['aria-hidden']], ['Thinking...', '3s', 'true']);
  clock.now = 1000;
  live.take({ step: SEARCHING });
  assert.deepEqual([words.textContent, waiting().length], ['Searching the web...', 0]);
  clock.now = 1200;
  live.take({ step: { ...SEARCHING, state: 'done' } });
  live.take({ step: going(2, 'Reading a page') });
  assert.deepEqual([words.textContent, waiting().map(([, { ms }]) => ms)], ['Searching the web...', [500]]);
  clock.now = 1700;
  fire();
  assert.deepEqual([words.textContent, waiting().length], ['Reading a page...', 0]);
});

test('a line that moves above the reply keeps its one clock', () => {
  const { live, timers } = liveLine();
  live.moveInto(new PageElement(), new PageElement());
  assert.deepEqual([...timers.values()].map(({ kind }) => kind), ['clock']);
  live.end();
  assert.equal(timers.size, 0);
});

test('no timer of the line outlives the reply', () => {
  const { live, clock, timers } = liveLine();
  clock.now = 1000;
  live.take({ step: SEARCHING });
  live.take({ step: going(2, 'Reading a page') });
  assert.equal(timers.size, 2);
  live.end();
  assert.equal(timers.size, 0);
});

test('the timers of the line end when another chat takes its place, and go on when the line comes back', () => {
  const { live, clock, button, words, seconds, timers, tick } = liveLine();
  clock.now = 1000;
  live.take({ step: SEARCHING });
  live.take({ step: going(2, 'Reading a page') });
  button.isConnected = false;
  tick();
  live.take({ step: going(3, 'Checking the answer') });
  assert.equal(timers.size, 0);
  button.isConnected = true;
  clock.now = 5000;
  live.moveInto(new PageElement(), new PageElement());
  assert.deepEqual([words.textContent, seconds.textContent, timers.size], ['Checking the answer...', '8s', 1]);
});

test('the line of another model stays as it was', () => {
  const { live, clock, words, waiting } = liveLine({ isArty: () => false });
  const texts = [SEARCHING, going(2, 'Running a command', { state: 'waiting' }), going(2, 'Ran a command', { state: 'done' }), { ...SEARCHING, state: 'done' }].map(step => {
    clock.now += 10;
    live.take({ step });
    return words.textContent;
  });
  assert.deepEqual(texts, ['Searching the web', 'Running a command, waiting for you', 'Searching the web', 'Searching the web']);
  assert.equal(waiting().length, 0);
});

test('the reply says whether Arty answers it, also when Auto picks the model later', async () => {
  const picks = [{ id: 'Arty', endpoint_id: 'a', own_tools: true }, { id: 'x', endpoint_id: 'a', is_arty: true }, { id: 'm', endpoint_id: 'e' }];
  for (const [at, expected] of [true, true, false].entries()) {
    const said = [];
    const page = newPage({ $: () => new PageElement(), showTypingIndicator: () => ({ remove() {} }), modelDisplayName: () => 'm', models: picks });
    page.load('chatSend.js');
    let isArty = null;
    page.showLiveSteps = (output, index, earlierMs, asked) => {
      isArty = asked;
      return { take: () => said.push(isArty()), record: () => null, end() {} };
    };
    Object.assign(page, {
      isAutoModel: model => model.id === 'auto', autoPickLabel: name => name, setStatus() {}, stopServerSpeech() {}, callModeActive: () => false,
      createReplyMeter: () => ({}), liveChatStats: { follow() {}, redraw() {}, stop() {} }, persistedChoice: () => false, persistSession: async () => {},
      replyRecord: () => ({}), wasAnswered: () => false, followTheEnd() {}, forgetOpenQuestions() {}, hideArtyWait() {}, watchArtyHeld() {},
    });
    const events = [{ step: STEP }, { model_choice: { model: picks[at].id, endpoint_id: picks[at].endpoint_id } }, { step: STEP }, { done: true }];
    const frames = events.map(event => `data: ${JSON.stringify(event)}\n\n`).join('');
    await page.streamReply({ turn: { stopped: false, setReplyId() {} }, model: { id: 'auto' }, aiIdx: 1, giveBack() {}, open: async () => new Response(frames) });
    assert.deepEqual(said, [false, expected]);
  }
});

const MOST_CODE_STEPS = 1000;
const SHAPES = ['a', '(', '(not done', '(done) ', ' ', ')', '://', '%', '\u{1F600}', '\u200b'];

function codeStepsOf(script, job) {
  const session = new inspector.Session();
  const ask = (method, params) => {
    let answer = null;
    session.post(method, params, (error, result) => { assert.ifError(error); answer = result; });
    return answer;
  };
  session.connect();
  ask('Profiler.enable');
  ask('Profiler.startPreciseCoverage', { callCount: true, detailed: true });
  delete require.cache[script];
  job(require(script));
  const { functions } = ask('Profiler.takePreciseCoverage').result.find(({ url }) => url === pathToFileURL(script).href);
  session.disconnect();
  return functions.flatMap(each => each.ranges).reduce((sum, range) => sum + range.count, 0);
}

test('a million hostile characters do not hold up the page', () => {
  const steps = codeStepsOf(require.resolve('../../static/replyStepsLogic.js'), page => {
    const list = page.createStepList({ now: () => 0 });
    for (const shape of SHAPES) {
      const hostile = shape.repeat(Math.ceil(1000000 / shape.length));
      page.usableStep({ ...STEP, label: hostile, detail: hostile, pages: [{ url: 'https://sea.example/' + hostile, title: hostile }] });
      list.takeFolderStep(hostile);
    }
  });
  assert.ok(steps > 0 && steps < MOST_CODE_STEPS, `${steps} steps`);
});

test('a long chat is scrolled to its newest message once, not once for every row', () => {
  const page = newPage({
    $: () => null, document: { createElement: tag => new PageElement(tag), addEventListener() {}, getElementById: () => null, body: new PageElement() },
    messages: Array.from({ length: 100 }, (_, n) => ({ role: n % 2 ? 'assistant' : 'user', content: 'm' })),
    escapeHtml: text => text, messageStamp: () => '', showOpenApprovals() {}, showOpenQuestions() {},
    scheduleContextRefresh() {},
  });
  const rows = [];
  const scrolledAt = [];
  page.output.querySelectorAll = () => [];
  page.output.appendChild = row => rows.push(row);
  Object.defineProperty(page.output, 'scrollTop', { set() { scrolledAt.push(rows.length); } });
  page.load('chatMessages.js');
  Object.assign(page, { renderAiContent() {}, addActionButtons() {}, showChatStats() {} });
  page.rerenderAll();
  assert.deepEqual([rows.length, scrolledAt], [100, [100]]);
  page.appendMessageRow('user', 100, null, []);
  assert.deepEqual(scrolledAt, [100, 101]);
});
