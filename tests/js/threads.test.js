'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const STATIC = path.join(__dirname, '..', '..', 'static');
const logic = require(path.join(STATIC, 'threadsLogic.js'));
const ANSWER_PAUSE_MS = 1000;
const CHATS = [{ id: 'c1', project_id: 'p1' }, { id: 'c2', project_id: 'p1' }, { id: 'c3', project_id: 'p2' },
  { id: 'c4', project_id: '' }, { id: 'c5' }];

const thread = changes => ({
  id: 't1', kind: 'reply', title: 'work', status: 'running', approvals: [], steps: [], delivered: [], answer: '',
  question: '', note: '', chat_id: 'c1', asked_title: '', ...changes,
});

test('a running thread with a waiting approval says it is waiting', () => {
  assert.equal(logic.threadStatusWords(thread({ approvals: [{}] })), 'waiting for your approval');
  assert.equal(logic.threadStatusWords(thread({ status: 'lost' })), 'lost in a restart');
});

test('only changes are announced, and nothing on first sight', () => {
  const before = [thread()];
  assert.deepEqual(logic.threadAnnouncements(null, before), []);
  assert.deepEqual(logic.threadAnnouncements(before, before), []);
  assert.deepEqual(logic.threadAnnouncements(before, [thread({ status: 'stopped' })]), ['Reply in "work": stopped']);
});

test('stop says when it could not', () => {
  assert.equal(logic.stopOutcomeWords({ stopped: true, could_not_stop: [] }), 'Stopped');
  assert.match(logic.stopOutcomeWords({ stopped: true, could_not_stop: ['mail may still finish'] }), /^Stopped, but mail/);
  assert.match(logic.stopOutcomeWords({ stopped: false, could_not_stop: ['still running'] }), /^Could not stop/);
});

test('an answer is offered to each chat once', () => {
  const question = thread({ kind: 'question', status: 'finished', answer: 'a', asked_title: 'other' });
  assert.deepEqual(logic.deliveryChoices(question).map(choice => choice.chat), ['asking', 'asked']);
  assert.deepEqual(logic.deliveryChoices({ ...question, delivered: ['asking'] }).map(choice => choice.chat), ['asked']);
  assert.deepEqual(logic.deliveryChoices({ ...question, status: 'running' }), []);
});

test('only chats of the same project are offered to ask', () => {
  const offered = (current, projectId) => logic.chatsToAsk(CHATS, current, projectId).map(chat => chat.id);
  assert.deepEqual(offered('c1', 'p1'), ['c2']);
  assert.deepEqual(offered('c4', ''), ['c5']);
});

test('the list of chats to ask leaves out other projects', async () => {
  const page = openThreadsPage(() => []);
  const shown = [];
  page.$('askChatSelect').append = option => shown.push(option);
  page.$('askChatSelect').replaceChildren = () => {};
  await page.context.listChatsToAsk();
  page.close();
  assert.equal(shown.length, 1);
});

test('temporary and unsaved chats cannot ask', () => {
  const asking = { currentChatId: 'c', temporary: false, askedChatId: 'd', question: 'why' };
  assert.equal(logic.askProblem(asking), '');
  assert.match(logic.askProblem({ ...asking, temporary: true }), /not saved/);
  assert.match(logic.askProblem({ ...asking, currentChatId: null }), /saved chat/);
});

class Element {
  constructor(tag) {
    Object.assign(this, { tag, children: [], className: '', textContent: '', hidden: false, disabled: false,
      attributes: {}, listeners: {}, dataset: {}, parent: null, offsetParent: {} });
    this.classList = {
      add: name => { this.className += ` ${name}`; },
      remove: name => { this.className = this.className.replace(` ${name}`, ''); },
    };
  }
  setAttribute(name, value) { this.attributes[name] = value; }
  removeAttribute(name) { delete this.attributes[name]; }
  addEventListener(type, listener) { this.listeners[type] = listener; }
  append(...children) { children.forEach(child => this.insertBefore(child, null)); }
  insertBefore(child, next) {
    child.remove();
    child.parent = this;
    this.children.splice(next ? this.children.indexOf(next) : this.children.length, 0, child);
  }
  remove() {
    if (Element.page.activeElement && this.contains(Element.page.activeElement)) Element.page.activeElement = null;
    if (this.parent) this.parent.children.splice(this.parent.children.indexOf(this), 1);
    this.parent = null;
  }
  replaceWith(other) {
    const { parent } = this;
    parent.insertBefore(other, this);
    this.remove();
  }
  contains(other) { return other === this || this.children.some(child => child.contains(other)); }
  focus() { Element.page.activeElement = this; }
  getBoundingClientRect() {
    let root = this;
    while (root.parent) root = root.parent;
    return { left: 0, top: everything(root).filter(element => element.className !== 'new-question').indexOf(this) };
  }
  querySelectorAll(selector) {
    return everything(this).filter(element => selector.startsWith('.') ? element.className.split(' ').includes(selector.slice(1)) : element.tag === 'button');
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  set innerHTML(value) { throw new Error('thread text must not go through innerHTML'); }
}

const everything = element => element.children.flatMap(child => [child, ...everything(child)]);

function openThreadsPage(threads, refusal = () => '') {
  const byId = new Map();
  const $ = id => {
    if (!byId.has(id)) byId.set(id, Object.assign(new Element('div'), { hidden: id === 'threadsModal' }));
    return byId.get(id);
  };
  const posts = [];
  const timers = new Set();
  Element.page = { createElement: tag => new Element(tag), activeElement: null };
  const later = (callback, delay) => {
    const timer = setTimeout(() => { timers.delete(timer); callback(); }, delay);
    timers.add(timer);
    return timer;
  };
  const context = vm.createContext({
    $, console, Option: function Option() { return new Element('option'); },
    document: Element.page,
    apiJson: async (url, options = {}) => {
      if (options.method === 'POST') posts.push(url);
      if (options.method === 'POST' && refusal()) throw new Error(refusal());
      return url === '/api/threads' ? { threads: threads() } : { sessions: CHATS };
    },
    busy: false, currentSessionId: 'c1', isTemporaryChat: () => false, currentModel: () => null,
    currentProjectId: () => 'p1',
    openSession: async () => {}, setTimeout: later, clearTimeout, setInterval: () => 0, clearInterval() {},
  });
  for (const script of ['uiLogic.js', 'answerGuard.js', 'replyStepsLogic.js', 'replySteps.js', 'threadsLogic.js', 'threads.js']) {
    vm.runInContext(fs.readFileSync(path.join(STATIC, script), 'utf8'), context, { filename: script });
  }
  return { context, $, posts, close: () => timers.forEach(clearTimeout) };
}

const settle = () => new Promise(resolve => { setImmediate(resolve); });
const button = (root, label) => everything(root).find(element => element.tag === 'button' && element.textContent === label);

test('the view shows what will run, approves that one request once, and keeps unchanged cards', async () => {
  const waiting = thread({ approvals: [{ id: 'p1', type: 'command', tool: 'run_shell', text: '<b>rm x</b>', cwd: '' }] });
  const page = openThreadsPage(() => [waiting]);
  try {
    page.$('threadsBtn').onclick();
    await settle();
    const [card] = page.$('threadsList').children;
    assert.equal(everything(card).find(element => element.tag === 'pre').textContent, '<b>rm x</b>');

    button(card, 'approve').onclick();
    await settle();
    assert.deepEqual(page.posts, [], 'a card just shown cannot be answered by a stray click');

    await new Promise(resolve => { setTimeout(resolve, ANSWER_PAUSE_MS + 50); });
    button(card, 'approve').onclick();
    await settle();
    assert.deepEqual(page.posts, ['/api/pending-shell/p1/approve']);

    await page.context.refreshThreads();
    assert.equal(page.$('threadsList').children.length, 1);
  } finally {
    page.$('threadsCloseBtn').onclick();
    page.close();
  }
});

const EDIT = { id: 'e1', type: 'edit', tool: 'edit_file', text: '+new', cwd: '/work/a.txt', untrusted: false, unsandboxed: false };
const COMMAND = { id: 'c1', type: 'command', tool: 'run_shell', text: 'rm -r x', cwd: '', untrusted: true, unsandboxed: true };
const answerable = () => new Promise(resolve => { setTimeout(resolve, ANSWER_PAUSE_MS + 50); });
const buttons = (root, label) => everything(root).filter(element => element.tag === 'button' && element.textContent === label);
const pressEnter = page => {
  const focused = page.context.document.activeElement;
  if (focused && focused.onclick && !focused.disabled) focused.onclick({ target: focused });
};

async function withThreads(first, run, refusal) {
  const shown = { threads: first };
  const page = openThreadsPage(() => shown.threads, refusal);
  page.show = async threads => {
    shown.threads = threads;
    await page.context.refreshThreads();
  };
  try {
    page.$('threadsBtn').onclick();
    await settle();
    await run(page, page.$('threadsList'));
  } finally {
    page.$('threadsCloseBtn').onclick();
    page.close();
  }
}

test('focus on one request never moves to another that arrives, and Enter answers only the first one', async () => {
  await withThreads([thread({ approvals: [EDIT] })], async (page, list) => {
    await answerable();
    const approveEdit = button(list, 'approve');
    approveEdit.focus();
    await page.show([thread({ approvals: [COMMAND, EDIT] })]);
    assert.equal(page.context.document.activeElement, approveEdit);
    pressEnter(page);
    await settle();
    assert.deepEqual(page.posts, [], 'a request that just moved takes no yes yet');
    await answerable();
    pressEnter(page);
    await settle();
    assert.deepEqual(page.posts, ['/api/pending-edits/e1/approve']);
  });
});

test('a request that goes away leaves the focus on the title, where Enter does nothing', async () => {
  await withThreads([thread({ approvals: [EDIT] })], async (page, list) => {
    await answerable();
    button(list, 'approve').focus();
    await page.show([thread({ approvals: [COMMAND] })]);
    await answerable();
    assert.equal(page.context.document.activeElement, page.$('threadsTitle'));
    pressEnter(page);
    await settle();
    assert.deepEqual(page.posts, []);
  });
});

test('answering a request leaves the focus on the title and not on the next request', async () => {
  await withThreads([thread({ approvals: [COMMAND, EDIT] })], async (page, list) => {
    await answerable();
    const [approveCommand] = buttons(list, 'approve');
    approveCommand.focus();
    pressEnter(page);
    pressEnter(page);
    await page.show([thread({ approvals: [EDIT] })]);
    pressEnter(page);
    await settle();
    assert.deepEqual(page.posts, ['/api/pending-shell/c1/approve']);
  });
});

test('a request pushed to another place takes no answer for a moment, one that stayed put still does', async () => {
  const above = thread({ id: 't0', title: 'above', approvals: [EDIT] });
  const below = thread({ id: 't2', title: 'below', approvals: [COMMAND] });
  await withThreads([above, below], async (page, list) => {
    await answerable();
    await page.show([{ ...above, note: 'one more line' }, below]);
    const [approveEdit, approveCommand] = buttons(list, 'approve');
    approveCommand.onclick();
    approveEdit.onclick();
    await settle();
    assert.deepEqual(page.posts, []);
  });
  await withThreads([above, below], async (page, list) => {
    await answerable();
    await page.show([above, { ...below, status: 'stopped' }]);
    buttons(list, 'approve')[0].onclick();
    await settle();
    assert.deepEqual(page.posts, ['/api/pending-edits/e1/approve']);
  });
});

test('a line of trouble above the list also makes the moved requests wait', async () => {
  await withThreads([thread({ approvals: [EDIT] })], async (page, list) => {
    await answerable();
    const { top } = button(list, 'approve').getBoundingClientRect();
    button(list, 'approve').getBoundingClientRect = () => ({ left: 0, top: top + page.$('threadsProblem').textContent.length });
    page.context.showThreadsText('threadsProblem', 'Could not load threads');
    button(list, 'approve').onclick();
    await settle();
    assert.deepEqual(page.posts, []);
  });
});

test('opening the view again makes every request wait again', async () => {
  await withThreads([thread({ approvals: [EDIT] })], async (page, list) => {
    await answerable();
    page.$('threadsCloseBtn').onclick();
    page.$('threadsBtn').onclick();
    await settle();
    button(list, 'approve').onclick();
    await settle();
    assert.deepEqual(page.posts, []);
  });
});

test('a request whose answer did not arrive can be answered again after a moment', async () => {
  let refusal = 'server is away';
  await withThreads([thread({ approvals: [EDIT] })], async (page, list) => {
    await answerable();
    button(list, 'approve').onclick();
    await settle();
    assert.equal(button(list, 'approve').disabled, false);
    refusal = '';
    button(list, 'approve').onclick();
    await settle();
    assert.equal(page.posts.length, 1);
    await answerable();
    button(list, 'approve').onclick();
    await settle();
    assert.equal(page.posts.length, 2);
  }, () => refusal);
});

test('focus on a card button stays with the same button of the same thread when the card is redrawn', async () => {
  const other = thread({ id: 't0', title: 'other' });
  await withThreads([thread()], async (page, list) => {
    button(list, 'Open chat').focus();
    await page.show([other, thread({ steps: [{ tool: 'run_shell', state: 'running' }] })]);
    assert.equal(page.context.document.activeElement, buttons(list, 'Open chat')[1]);
    await page.show([other]);
    assert.equal(page.context.document.activeElement, page.$('threadsTitle'));
  });
});

test('a request shows its warnings and where an edit goes', async () => {
  await withThreads([thread({ approvals: [COMMAND, EDIT] })], async (page, list) => {
    const notes = everything(list).filter(element => element.attributes.role === 'note').map(element => element.textContent);
    assert.equal(notes.length, 2);
    assert.match(notes[0], /Untrusted content/);
    assert.match(notes[1], /without a sandbox/);
    const headers = everything(list).filter(element => element.className === 'diff-card-header');
    assert.deepEqual(headers.map(element => element.textContent), ['Run this command', 'Write this change to /work/a.txt']);
  });
});

test('a thread has the line of a reply instead of a list, and its steps are plain words', async () => {
  const started = '2026-01-01T10:00:00+00:00';
  const steps = [{ tool: 'mcp__files__read_file', state: 'done' }, { tool: '<b>x</b>', state: 'failed' }];
  const finished = thread({ status: 'finished', started, finished: '2026-01-01T10:00:12+00:00', steps });
  assert.deepEqual(logic.threadSteps(finished).map(({ label, state }) => [label, state]), [['Read file', 'done'], ['<b>x</b>', 'failed']]);
  const running = thread({ id: 't2', started: new Date(Date.now() - 65000).toISOString(), steps: [{ tool: 'run_shell', state: 'running' }] });
  await withThreads([finished, running, thread({ id: 't3', status: 'lost', started, finished: '', steps })], async (page, list) => {
    assert.deepEqual(list.querySelectorAll('.steps-words').map(words => words.textContent), ['Thought for 12s', 'Run shell', 'Steps']);
    assert.deepEqual(list.querySelectorAll('.steps-seconds').map(seconds => seconds.textContent), ['1m 5s']);
  });
});
