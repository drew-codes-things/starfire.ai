'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const { PageElement, newPage } = require('./page_scripts.js');

const STATIC = path.join(__dirname, '..', '..', 'static');
const notes = require(path.join(STATIC, 'pluginNotes.js'));
const uiLogic = require(path.join(STATIC, 'uiLogic.js'));
const artyLogic = require(path.join(STATIC, 'artyLiveLogic.js'));

const FOOTER = 'Checked by the house rules.';
const HOSTILE = '<img src=x onerror=alert(1)>';
const MODEL = { id: 'general:14b', endpoint_id: 'e1' };
const plain = value => JSON.parse(JSON.stringify(value));

test('the note under a reply names every plugin and what it did', () => {
  assert.equal(notes.pluginNoteText({}), '');
  assert.equal(notes.pluginNoteText({ plugins: { request: ['A', 'B'], reply: ['C'], failed: ['D'] } }),
    'Changed before it was sent by: A, B. Changed after the model wrote it by: C. Had an error and did not change everything: D.');
  assert.equal(notes.pluginNoteText({ plugins: { blocked: 'A' } }), 'Stopped by the plugin A, no model answered.');
});

test('a changed reply says that its check marks are older than the change', () => {
  const stepList = { steps: [{ kind: 'check' }] };
  assert.match(notes.pluginNoteText({ plugins: { reply: ['A'] }, stepList }), /checks in its steps were made before that change/);
  assert.doesNotMatch(notes.pluginNoteText({ plugins: { request: ['A'] }, stepList }), /checks/);
  assert.doesNotMatch(notes.pluginNoteText({ plugins: { reply: ['A'] }, stepList: { steps: [{ kind: 'search' }] } }), /checks/);
});

test('a note from a damaged saved reply does not break the page', () => {
  for (const plugins of ['x', { reply: 'x' }, { reply: [null, 3, {}] }, { blocked: {} }, []]) {
    assert.equal(notes.pluginNoteText({ plugins }), '', JSON.stringify(plugins));
  }
});

test('names of plugins are shown as text and never as markup', () => {
  const page = newPage();
  page.load('pluginNotes.js');
  const note = page.pluginNoteElement({ plugins: { reply: [HOSTILE] } });
  assert.ok(note.textContent.includes(HOSTILE));
  assert.equal(note.innerHTML, '');
});

test('only a footer a plugin added is taken off the end of a reply', () => {
  assert.equal(notes.withoutPluginFooter({ footer: FOOTER }, `Yes.\n\n${FOOTER}`), 'Yes.');
  assert.equal(notes.withoutPluginFooter({ footer: FOOTER }, 'Yes.'), 'Yes.');
  assert.equal(notes.withoutPluginFooter({ reply: ['A'] }, `Yes.\n\n${FOOTER}`), `Yes.\n\n${FOOTER}`);
});

test('a continued reply names the plugins of both halves and has the footer of the last', () => {
  assert.equal(notes.joinedPlugins(null, null), null);
  assert.deepEqual(notes.joinedPlugins({ request: ['A'], reply: ['B'], footer: 'old' }, { reply: ['B', 'C'], footer: 'new' }),
    { request: ['A'], reply: ['B', 'C'], footer: 'new' });
  assert.deepEqual(notes.joinedPlugins({ reply: ['B'], footer: 'old' }, null), { reply: ['B'] });
});

test('a chat handed to ArtyBox leaves out what a plugin stopped, also after the notice was continued', async () => {
  const stopped = notes.joinedPlugins({ blocked: 'Cards' }, { reply: ['B'] });
  assert.equal(stopped.blocked, 'Cards');
  const offered = [];
  const page = newPage({ $: () => new PageElement(), window: {}, showToast() {}, currentChatTitle: () => 'q', sourceSessionId: () => 'chat-1',
    apiJson: async (url, options) => (url === '/api/artybox/chat' ? options.body : {}),
    handOverToArtyBox: async ({ offer }) => { offered.push(await offer); return 'taken'; } });
  page.document.querySelectorAll = () => [];
  page.withoutCutOffNote = uiLogic.withoutCutOffNote;
  page.load('askCards.js', 'pluginNotes.js', 'artyboxContinue.js');
  const { chatForArtyBox, artyBoxOutcome, visibleMessages } = require(path.join(STATIC, 'artyboxContinueLogic.js'));
  Object.assign(page, { chatForArtyBox, artyBoxOutcome, visibleMessages });
  page.messages = [{ role: 'user', content: 'hello' }, { role: 'assistant', content: 'hi' },
    { role: 'user', content: 'card 4111' }, { role: 'assistant', content: 'Not sent.', plugins: stopped },
    { role: 'user', content: 'carry on' }];
  await page.continueInArtyBox();
  assert.deepEqual(plain(offered[0].messages).map(message => message.content), ['hello', 'hi', 'carry on']);
});

test('ArtyBox gets only what the server lets out, after an import or a stopped turn too', async () => {
  const asked = [];
  const offered = [];
  const toasts = [];
  const page = newPage({ $: () => new PageElement(), window: {}, showToast: text => toasts.push(text), currentChatTitle: () => 'card 4111',
    sourceSessionId: () => 'chat-1', apiJson: async (url, options) => {
      if (url !== '/api/artybox/chat') return {};
      asked.push(options);
      return { title: '', messages: options.body.messages.filter(({ content }) => !content.includes('4111')) };
    }, handOverToArtyBox: async ({ offer }) => { offered.push(await offer); return offered.at(-1) ? 'taken' : 'empty'; } });
  page.document.querySelectorAll = () => [];
  page.withoutCutOffNote = uiLogic.withoutCutOffNote;
  page.load('askCards.js', 'pluginNotes.js', 'artyboxContinue.js');
  const { chatForArtyBox, artyBoxOutcome, visibleMessages } = require(path.join(STATIC, 'artyboxContinueLogic.js'));
  Object.assign(page, { chatForArtyBox, artyBoxOutcome, visibleMessages });
  const stopped = { role: 'user', content: 'card 4111', created: '2026-01-01T00:00:00Z' };
  page.messages = [{ role: 'user', content: 'hello' }, { role: 'assistant', content: 'hi' }, stopped];
  await page.continueInArtyBox();
  assert.deepEqual(plain(asked[0]), { method: 'POST', body: { title: 'card 4111', session_id: 'chat-1', messages: plain(page.messages) } });
  assert.doesNotMatch(JSON.stringify(offered[0]), /4111/);
  assert.deepEqual(plain(offered[0].messages), [{ role: 'user', content: 'hello' }, { role: 'assistant', content: 'hi' }]);
  page.messages = [stopped];
  await page.continueInArtyBox();
  assert.equal(offered[1], null);
  assert.deepEqual(toasts, ['ArtyBox took this chat.', 'There is nothing in this chat to continue yet.']);
});

test('a helper request sends the conversation as messages, so the server can leave some out', async () => {
  const sent = [];
  const page = newPage({ prefs: { autoTitle: true, autoTags: true }, messages: [{ role: 'user', content: 'card 4111', created: 'x' }],
    fetch: async (url, options) => { sent.push(JSON.parse(options.body)); return { ok: true, json: async () => ({ text: '' }) }; } });
  Object.assign(page, { sentSeconds: uiLogic.sentSeconds, currentSessionId: 'chat-1' });
  page.load('askCards.js', 'helperTasks.js');
  await page.describeNewSession('chat-1', MODEL);
  await page.showFollowUps(new PageElement(), MODEL);
  assert.equal(sent.length, 3);
  for (const { prompt, messages, source_session_id: chat } of sent) {
    assert.equal(chat, 'chat-1');
    assert.doesNotMatch(prompt, /4111/);
    assert.deepEqual(messages, [{ role: 'user', content: 'card 4111' }]);
  }
});

test('a rating of a reply that a plugin changed is not sent to Arty', () => {
  const rated = { isAdmin: true, ownTools: true, temporary: false, hasText: true };
  assert.equal(artyLogic.artyCanRateOnArty({ ...rated, changedByPlugins: false }), true);
  assert.equal(artyLogic.artyCanRateOnArty({ ...rated, changedByPlugins: true }), false);
});

function chatPage(overrides = {}) {
  const nothing = () => {};
  const page = newPage({
    withoutCutOffNote: uiLogic.withoutCutOffNote, isCutOffNote: uiLogic.isCutOffNote, sentSeconds: () => null,
    withAnswersTold: list => list, markdownRender: text => text, showTypingIndicator: () => ({ remove: nothing }),
    modelDisplayName: model => model.id, autoPickLabel: name => name, stopServerSpeech: nothing,
    callModeActive: () => false, modelHasServerVoice: () => false, setStatus: nothing, createReplyMeter: () => ({}),
    liveChatStats: { follow: nothing, redraw: nothing, stop: nothing }, hideArtyWait: nothing, watchArtyHeld: nothing,
    replyRecord: () => ({}), noteText: nothing, decorateCodeBlocks: nothing, showInlineMedia: nothing,
    addActionButtons: nothing, verifyCodeBlocks: nothing, tellDesktopTheReplyIsReady: nothing, describeNewSession: nothing,
    forgetOpenQuestions: nothing, wasAnswered: () => false,
    createStreamRenderer: () => ({ all: '', push(text) { this.all += text; }, finish: nothing, text() { return this.all; } }),
    $: () => new PageElement(), ...overrides,
  });
  page.load('pluginNotes.js', 'replyFollow.js', 'chatSend.js');
  return page;
}

test('what goes to the model next has no plugin footer, also above a cut-off note', () => {
  const cutOff = '\n\n(This reply hit the length limit and was cut off here. Use Continue to carry on.)';
  const page = chatPage();
  const sent = page.apiMessages([
    { role: 'user', content: 'q' },
    { role: 'assistant', content: `Yes.\n\n${FOOTER}`, plugins: { reply: ['A'], footer: FOOTER } },
    { role: 'assistant', content: `No.\n\n${FOOTER}${cutOff}`, plugins: { reply: ['A'], footer: FOOTER } },
    { role: 'assistant', content: `Mine.\n\n${FOOTER}` }]);
  assert.deepEqual(plain(sent).map(message => message.content), ['q', 'Yes.', 'No.', `Mine.\n\n${FOOTER}`]);
});

test('a streamed reply shows the note while it is written and keeps it', async () => {
  const row = new PageElement();
  const page = chatPage({ appendMessageRow: () => ({ row, content: new PageElement(), actions: new PageElement() }) });
  page.messages = [{ role: 'user', content: 'q' }];
  const seen = [];
  page.readReplyFrames = async (reader, onEvent) => {
    const events = [{ plugins: { request: ['A'] } }, { delta: 'a dog' }, { plugins: { request: ['A'], reply: ['B'] } }, { done: true }];
    for (const event of events) {
      onEvent(event);
      seen.push((row.querySelector('.plugin-note') || {}).textContent || '');
    }
  };
  await page.streamReply({ turn: { stopped: false, setReplyId() {}, replyId: 'r1' }, model: MODEL, aiIdx: 1, startsNewChat: false,
    giveBack() {}, open: async () => ({ ok: true, body: { getReader: () => null } }) });
  assert.deepEqual(plain(page.messages[1].plugins), { request: ['A'], reply: ['B'] });
  assert.equal(seen[1], 'Changed before it was sent by: A.');
  assert.equal(seen[2], 'Changed before it was sent by: A. Changed after the model wrote it by: B.');
  assert.equal(row.all().filter(node => node.className === 'plugin-note').length, 1);
});

test('continuing a reply takes the old footer off and names the plugins of both halves', async () => {
  let sent = null;
  const events = [{ plugins: { reply: ['B'], footer: FOOTER } }, { delta: `two.\n\n${FOOTER}` }];
  const page = chatPage();
  Object.assign(page, {
    fetch: async (url, options) => { sent = JSON.parse(options.body); return { ok: true }; },
    readProgressStream: async (response, onEvent) => events.forEach(onEvent),
    models: [MODEL], currentModel: () => MODEL, isAutoModel: () => false, sideChatContext: (side, list) => list,
    chatOptions: () => ({}), persistSession: async () => {}, beginTurn: () => ({ signal: null }),
    messages: [{ role: 'user', content: 'q' },
      { role: 'assistant', content: `One\n\n${FOOTER}`, plugins: { request: ['A'], footer: FOOTER } }],
  });
  page.els.sysPrompt.value = '';
  page.els.output.querySelector = () => new PageElement();
  await page.continueResponse(1);
  assert.equal(sent.messages[1].content, 'One');
  assert.equal(sent.source_session_id, 'chat-1');
  assert.equal(page.messages[1].content, `One two.\n\n${FOOTER}`);
  assert.deepEqual(plain(page.messages[1].plugins), { request: ['A'], reply: ['B'], footer: FOOTER });
});

test('a message in a side chat says from which saved chat its older messages are', async () => {
  const sent = [];
  const sideLogic = require(path.join(STATIC, 'sideChat.js'));
  const page = chatPage({
    fetch: async (url, options) => { sent.push(JSON.parse(options.body)); return { ok: false, status: 500, json: async () => ({}) }; },
    ...sideLogic, isTemporaryChat: () => true, newTurnId: () => 't1', createReplyTurn: () => ({ stopped: false, turnId: 't1' }),
    releasingOnFailure: uiLogic.releasingOnFailure || (act => act()), clearFollowUps() {}, showArtyWait() {}, isFolderOpenHere: () => false, desktopScreenOffered: async () => false,
    desktopBrowserOffered: async () => false, desktopControlForThisChat: async () => ({}), modelHasOwnTools: () => false, isOfflineModel: () => false,
    enabledMcpServers: new Set(), enabledBuiltinTools: new Set(), switchedOnToolsField: () => ({}), chatOptions: () => ({}),
    appendMessageRow: () => ({ row: new PageElement(), content: new PageElement(), actions: new PageElement() }),
  });
  page.messages = [{ role: 'user', content: 'q' }, { role: 'assistant', content: 'a' }];
  page.enterSideChat();
  assert.deepEqual([page.currentSessionId, page.messages.length, page.sourceSessionId()], [null, 0, 'chat-1']);
  await page.send('and this?', MODEL);
  assert.equal(sent[0].source_session_id, 'chat-1');
  assert.deepEqual(sent[0].messages.map(message => message.content), ['q', 'a', 'and this?']);
  assert.equal('session_id' in sent[0], false);
});

test('a helper request says when each message was sent, because a mark is found by its time', () => {
  const page = newPage({ messages: [{ role: 'user', content: 'q', created: '1970-01-01T00:00:05.700Z' }, { role: 'assistant', content: 'a' }] });
  page.sentSeconds = uiLogic.sentSeconds;
  page.load('askCards.js', 'helperTasks.js');
  assert.deepEqual(plain(page.latestConversation(2)), [{ role: 'user', content: 'q', time: 5 }, { role: 'assistant', content: 'a' }]);
});

test('a code fix that a plugin changed is not put into the code', async () => {
  const answers = [{ text: '```js\nok\n```' }, { text: '```js\nok\n```', changed_by_plugins: true }];
  const page = newPage({
    fetch: async () => ({ ok: true, json: async () => answers.shift() }), extractCodeBlocks: () => [{ code: 'ok' }],
  });
  const source = fs.readFileSync(path.join(STATIC, 'codeBlocks.js'), 'utf8');
  vm.runInContext(/^async function requestCodeFix\(.*?^}$/ms.exec(source)[0], page);
  const block = { code: 'x', lang: 'js', fenceLine: '```js', closeLine: '```' };
  assert.equal(await page.requestCodeFix(MODEL, block, { message: 'x' }), 'ok');
  assert.equal(await page.requestCodeFix(MODEL, block, { message: 'x' }), null);
});

const SAVED = { id: 'p1', name: HOSTILE, version: '1.0', enabled: false, everyone: true, account_ids: [],
  changes: ['Adds under each reply: “x”'], problem: null };
const SECOND = { ...SAVED, id: 'p2', name: 'Second', enabled: true, everyone: false, account_ids: ['u1'],
  problem: { text: 'a pattern took longer than 1 s on one line', at: '2026-01-02T03:04:05+00:00', count: 3 } };
const ACCOUNTS = [{ id: 'u1', name: 'Sam', email: 'sam@example.com' }, { id: 'u2', name: 'Kim', email: 'kim@example.com' }];
const SHOWN = { name: 'Tidy', version: '2.0', touches: ['the text of a reply'], changes: ['Hides x'], seen: 'digest' };

function settingsPage({ held = ['plugins.manage'], plugins = [SAVED, SECOND], refuses = null, notice = '', unreadableMarks = [] } = {}) {
  const elements = new Map();
  const asked = [];
  const page = newPage({
    currentUser: { permissions: held }, encodeURIComponent, confirmRemove: async () => true,
    $: id => elements.get(id) || elements.set(id, new PageElement()).get(id),
    accountRequest: async (method, url, body) => {
      asked.push([method, url, body]);
      if (method !== 'GET' && refuses) throw new Error(refuses);
      return method === 'GET' ? { plugins, accounts: ACCOUNTS, notice, unreadable_marks: unreadableMarks } : url.endsWith('/check') ? SHOWN : { name: 'Tidy' };
    },
  });
  PageElement.prototype.replaceChildren = function replaceChildren(...children) { this.childNodes = []; this.append(...children); };
  page.load('permissionLogic.js', 'settingsPlugins.js');
  const element = id => page.$(id);
  const button = label => element('pluginList').all().find(node => (node.attributes['aria-label'] || '') === label);
  return { page, asked, element, button, changes: () => plain(asked.filter(([method]) => method !== 'GET')) };
}

test('a file is shown in words first and installed only after a second click, with the proof of what was shown', async () => {
  const made = settingsPage();
  await made.element('installPluginBtn').onclick();
  assert.deepEqual(made.changes(), []);
  made.element('pluginFile').files = [{ text: async () => 'the file' }];
  await made.element('pluginFile').onchange();
  assert.deepEqual(made.changes(), [['POST', '/api/plugins/check', { file: 'the file' }]]);
  assert.equal(made.element('pluginPreview').hidden, false);
  assert.deepEqual(made.element('pluginChanges').texts(), ['Hides x']);
  await made.element('installPluginBtn').onclick();
  assert.deepEqual(made.changes()[1], ['POST', '/api/plugins', { file: 'the file', seen: 'digest' }]);
  assert.match(made.element('pluginResult').textContent, /off until you turn it on/);
  assert.equal(made.element('pluginPreview').hidden, true);
});

test('a refused file shows why and cannot be installed', async () => {
  const made = settingsPage({ refuses: 'this file is not a plugin' });
  made.element('pluginFile').files = [{ text: async () => '{' }];
  await made.element('pluginFile').onchange();
  assert.equal(made.element('pluginResult').textContent, 'this file is not a plugin');
  assert.equal(made.element('pluginPreview').hidden, true);
  await made.element('installPluginBtn').onclick();
  assert.equal(made.changes().length, 1);
});

test('the list shows the order, the switch, the accounts and the last error, all as text', async () => {
  const made = settingsPage();
  await made.page.refreshPlugins();
  const rows = made.element('pluginList').childNodes.map(row => row.texts().join(' '));
  assert.ok(rows[0].startsWith(`1. ${HOSTILE} 1.0`) && rows[0].includes('off · all accounts'));
  assert.ok(rows[1].startsWith('2. Second 1.0') && rows[1].includes('on · Sam'));
  assert.match(rows[1], /Last error: a pattern took longer than 1 s on one line \(.*3 in all\)/);
  assert.ok(made.element('pluginList').all().every(node => !node.innerHTML));
  assert.deepEqual([made.button(`Run ${HOSTILE} earlier`).disabled, made.button('Run Second later').disabled], [true, true]);
});

test('a list that was read from the good copy says so above the plugins', async () => {
  const made = settingsPage({ notice: 'the last good copy is used' });
  await made.page.refreshPlugins();
  const rows = made.element('pluginList').childNodes.map(row => row.texts().join(' '));
  assert.deepEqual([rows.length, rows[0]], [3, 'the last good copy is used']);
});

test('unreadable marks of blocked messages are told above the plugins and go only after a question', async () => {
  const marks = { id: 'unreadable-marks-u1', account: HOSTILE, problem: 'they cannot be read' };
  const made = settingsPage({ unreadableMarks: [marks] });
  await made.page.refreshPlugins();
  const rows = made.element('pluginList').childNodes.map(row => row.texts().join(' '));
  assert.equal(rows.length, 3);
  assert.equal(rows[0], `Blocked messages of ${HOSTILE} let these chats go on they cannot be read`);
  assert.ok(made.element('pluginList').all().every(node => !node.innerHTML));
  made.page.confirmRemove = async () => false;
  await made.button(`Let the chats of ${HOSTILE} go on`).onclick();
  assert.deepEqual(made.changes(), []);
  made.page.confirmRemove = async () => true;
  await made.button(`Let the chats of ${HOSTILE} go on`).onclick();
  assert.deepEqual(made.changes(), [['DELETE', '/api/plugins/unreadable-marks-u1', null]]);
});

test('the buttons switch, move and choose accounts', async () => {
  const made = settingsPage();
  await made.page.refreshPlugins();
  await made.button(`Turn on ${HOSTILE}`).onclick();
  await made.button('Turn off Second').onclick();
  await made.button('Run Second earlier').onclick();
  await made.button('Save the accounts of Second').onclick();
  await made.button('Remove Second').onclick();
  assert.deepEqual(made.changes(), [
    ['PATCH', '/api/plugins/p1', { enabled: true }], ['PATCH', '/api/plugins/p2', { enabled: false }],
    ['PATCH', '/api/plugins/p2', { position: 0 }],
    ['PATCH', '/api/plugins/p2', { everyone: false, account_ids: ['u1'] }], ['DELETE', '/api/plugins/p2', null]]);
});

test('an account that may not manage plugins asks the server for nothing', async () => {
  const made = settingsPage({ held: ['chats.write'] });
  await made.page.refreshPlugins();
  assert.deepEqual(made.asked, []);
});
