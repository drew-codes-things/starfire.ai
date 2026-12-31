'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const STATIC = path.join(__dirname, '..', '..', 'static');
const logic = require(path.join(STATIC, 'uiLogic.js'));
const source = fs.readFileSync(path.join(STATIC, 'chatSend.js'), 'utf8').replace(/\r\n/g, '\n');
const functionSource = name => new RegExp(`^(async )?function ${name}\\(.*?^}$`, 'ms').exec(source)[0];
const plain = value => JSON.parse(JSON.stringify(value));

const QUOTE = { role: 'user', content: '[Quoted answer]', answerId: 'a1' };
const QUESTION = { role: 'user', content: 'hello' };

function chatPage(messages, putAnswer = { ok: true, kept_answers: [] }) {
  const nothing = () => {};
  const row = { classList: { add: nothing, remove: nothing } };
  const page = {
    messages, currentSessionId: 'c1', removedAnswers: new Set(), puts: [], printed: [], redrawn: 0,
    localStorage: { setItem: nothing, removeItem: nothing }, els: { output: {} }, prefs: {}, window: {}, performance,
    leavingPage: false, activeSpeaker: null, currentModel: () => null, isTemporaryChat: () => false,
    sideChat: null, toolsSwitchedOnHere: new Set(), currentProjectId: () => '',
    currentChatControls: () => ({}), refreshSidebar: nothing, onChatChanged: nothing, takePendingFolderId: () => '', chosenFolderId: () => '',
    rerenderAll: () => { page.redrawn += 1; }, rerenderInPlace: () => { page.redrawn += 1; }, addKeptAnswers: logic.addKeptAnswers,
    scrollToNewest: nothing, followTheEnd: nothing,
    fetch: async (url, options) => {
      page.puts.push(JSON.parse(options.body));
      return { ok: true, json: async () => putAnswer };
    },
    showTypingIndicator: () => ({ remove: nothing }),
    showLiveSteps: () => ({ take: nothing, takeFolderStep: nothing, moveInto: nothing, record: () => null, end: nothing }), modelDisplayName: () => 'model', stopServerSpeech: nothing,
    callModeActive: () => false, modelHasServerVoice: () => false, isAutoModel: () => false, setStatus: nothing,
    autoPickLabel: name => name, createReplyMeter: () => ({}), modelHasOwnTools: () => false, hideArtyWait: nothing,
    liveChatStats: { follow: nothing, redraw: nothing, stop: nothing }, noteText: nothing, replyRecord: () => ({}),
    isCutOffNote: () => false, markdownRender: text => text, decorateCodeBlocks: nothing, showInlineMedia: nothing,
    appendMessageRow: () => ({ content: row, actions: {}, row }), addActionButtons: nothing, releaseComposer: nothing,
    createStreamRenderer: () => { let text = ''; return { push: more => { text += more; }, finish: nothing, text: () => text }; },
    printLine: text => page.printed.push(text), watchArtyHeld: nothing, tellDesktopTheReplyIsReady: nothing,
    describeNewSession: nothing, verifyCodeBlocks: nothing, linkCitations: nothing, citedSources: () => [],
    forgetOpenQuestions: nothing, wasAnswered: () => false,
  };
  vm.createContext(page);
  ['openChat', 'isShown', 'modelAndControls', 'persistSession', 'assistantMessage', 'streamReply'].forEach(name => vm.runInContext(functionSource(name), page));
  return page;
}

function streamed(page, events) {
  page.readReplyFrames = async (reader, onEvent) => events.forEach(onEvent);
  return page.streamReply({
    turn: { stopped: false, setReplyId: () => {}, replyId: 'r1' }, model: { id: 'm', endpoint_id: 'e' }, aiIdx: 1,
    startsNewChat: false, giveBack: () => {}, open: async () => ({ ok: true, body: { getReader: () => null } }),
  });
}

test('a reply stopped from the Threads view is saved once and marked as stopped', async () => {
  const page = chatPage([QUESTION]);
  await streamed(page, [{ delta: 'half a rep' }, { stopped: true }]);
  assert.equal(page.puts.length, 1);
  const [, reply] = page.puts[0].messages;
  assert.deepEqual([reply.content, reply.stopped, page.puts[0].messages.length], ['half a rep', true, 2]);
  assert.ok(page.printed.includes('- stopped -'));
});

test('a finished reply is not marked as stopped', async () => {
  const page = chatPage([QUESTION]);
  await streamed(page, [{ delta: 'whole' }, { done: true }]);
  assert.equal('stopped' in page.puts[0].messages[1], false);
});

test('a stopped reply says so in its heading', () => {
  assert.equal(logic.replyModelLabel({ model: 'm', stopped: true }), 'm \u00b7 stopped');
  assert.equal(logic.replyModelLabel({ model: 'm' }), 'm');
});

test('a save takes in an answer that was added from another page, once', async () => {
  const page = chatPage([QUESTION, { role: 'user', content: 'typed here' }],
    { ok: true, kept_answers: [{ index: 1, message: QUOTE }] });
  await page.persistSession();
  assert.deepEqual(plain(page.messages), [QUESTION, QUOTE, { role: 'user', content: 'typed here' }]);
  await page.persistSession();
  assert.equal(page.messages.length, 3);
  assert.equal(page.redrawn, 1);
});

test('a removed answer is named in the save until a save went through', async () => {
  const page = chatPage([QUESTION]);
  page.removedAnswers.add('a1');
  await page.persistSession();
  await page.persistSession();
  assert.deepEqual(page.puts.map(put => put.removed_answers), [['a1'], []]);
});

test('deleting an added answer remembers that it was removed on purpose', () => {
  const deleting = fs.readFileSync(path.join(STATIC, 'chatMessages.js'), 'utf8');
  const body = /^async function deleteMessage\(.*?^}$/ms.exec(deleting.replace(/\r\n/g, '\n'))[0];
  const page = { messages: [QUOTE, QUESTION], busy: false, removedAnswers: new Set(), showDialog: async () => true,
    rerenderInPlace: () => {}, persistSession: () => {} };
  vm.createContext(page);
  vm.runInContext(body, page);
  return page.deleteMessage(0).then(() => {
    assert.deepEqual([...page.removedAnswers], ['a1']);
    assert.deepEqual(plain(page.messages), [QUESTION]);
  });
});

function failingSend(messages, whileSending = () => {}) {
  const page = chatPage(messages);
  const nothing = () => {};
  Object.assign(page, {
    COMPOSER_MAX_HEIGHT_PX: 200, crypto: {}, newTurnId: () => 't1',
    beginTurn: () => ({ turnId: 't1', stopped: false }), clearFollowUps: nothing, showArtyWait: nothing, saveDraft: nothing,
    isFolderOpenHere: () => false, desktopScreenOffered: async () => false, desktopBrowserOffered: async () => false,
    desktopControlForThisChat: async () => ({}), sourceSessionId: () => '', chatOptions: () => ({}), switchedOnToolsField: () => ({}),
    els: { sendBtn: {}, stopBtn: {}, sysPrompt: { value: '' }, input: { value: 'typed', style: {}, scrollHeight: 20 }, output: {} },
    streamReply: async ({ giveBack }) => { whileSending(page); giveBack(); },
  });
  vm.runInContext(functionSource('sendWhileBusy'), page);
  return page;
}

const EARLIER = [QUESTION, { role: 'assistant', content: 'hi' }];

test('a failed send takes its own message back and saves the chat without it', async () => {
  const page = failingSend([...EARLIER]);
  await page.sendWhileBusy('typed', { id: 'm', endpoint_id: 'e' }, {});
  assert.deepEqual(plain(page.messages), EARLIER);
  assert.deepEqual(page.puts.map(put => put.messages.length), [3, 2]);
  assert.equal(page.els.input.value, 'typed');
});

test('a failed send leaves another chat that opened meanwhile as it is', async () => {
  const other = [{ role: 'user', content: 'other chat' }, { role: 'assistant', content: 'its last answer' }];
  const page = failingSend([...EARLIER], shown => { shown.messages = [...other]; shown.currentSessionId = 'c2'; });
  await page.sendWhileBusy('typed', { id: 'm', endpoint_id: 'e' }, {});
  assert.deepEqual(plain(page.messages), other);
  assert.equal(page.puts.length, 1);
});
