'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');

const { PageElement, newPage } = require('./page_scripts.js');

const MODEL = { id: 'general:14b', endpoint_id: 'e1' };
const plain = value => JSON.parse(JSON.stringify(value));
const HELD = { role: 'user', content: 'card 4111', created: '2026-01-01T00:00:01Z' };
const CHAT = [{ role: 'user', content: 'hello' }, { role: 'assistant', content: 'hi' }, HELD,
  { role: 'assistant', content: 'Not sent.' }, { role: 'user', content: 'and now?' }, { role: 'assistant', content: 'fine' }];

function branchingPage(answer) {
  const sent = [];
  const page = newPage({ messages: CHAT.slice(), regenerateChoice: () => null, currentModel: () => MODEL,
    refuseOfflineModel: async () => false, requestToRepeat: asked => ({ before: [], text: asked.content }),
    chatTitleFrom: () => 'hello', fetch: async () => answer });
  page.load('chatMessages.js');
  page.regenerateModelSelect = () => new PageElement('select');
  page.labelActionButton = () => {};
  page.autosizeEditTextarea = () => {};
  page.output.querySelectorAll = () => [];
  page.rerenderAll = () => {};
  page.send = text => sent.push([plain(page.messages), page.currentSessionId, text]);
  return { page, sent };
}

async function regenerate(page) {
  const actions = new PageElement();
  page.addRegenerateButton(actions, 5);
  await actions.all().find(node => node.tag === 'button').onclick();
}

async function edit(page) {
  const box = new PageElement();
  page.output.querySelector = () => box;
  page.startEdit(4);
  await box.all().find(node => node.textContent === 'save & resend').onclick();
}

for (const [name, act] of [['regenerating', regenerate], ['editing', edit]]) {
  test(`${name} goes on with the messages the server put into the branch`, async () => {
    const { page, sent } = branchingPage({ ok: true, json: async () => ({ id: 'chat-2', messages: CHAT.slice(0, 2) }) });
    await act(page);
    assert.deepEqual(sent, [[CHAT.slice(0, 2), 'chat-2', 'and now?']]);
  });

  test(`${name} sends nothing and keeps the chat when the server makes no branch`, async () => {
    const { page, sent } = branchingPage({ ok: false, status: 503, json: async () => ({ detail: 'a data file could not be opened' }) });
    await act(page);
    assert.deepEqual([sent, plain(page.messages), page.currentSessionId], [[], CHAT, 'chat-1']);
    assert.match(page.output.texts().at(-1), /nothing was sent: a data file could not be opened/);
  });
}

function exportingPage(overrides) {
  const asked = [];
  const saved = [];
  const page = newPage({ $: () => new PageElement(), messages: CHAT.slice(), currentModel: () => MODEL, currentChatTitle: () => 'q',
    withAnswersTold: list => list, isNarrowScreen: () => false, encodeURIComponent,
    apiJson: async url => { asked.push(url); return { title: 'q', messages: CHAT.slice(0, 2) }; }, ...overrides });
  Object.assign(page.document, { documentElement: new PageElement(), querySelectorAll: () => [] });
  page.load('sidebar.js', 'chatSend.js');
  page.downloadText = (name, text) => saved.push(text);
  return { page, asked, saved };
}

for (const format of ['md', 'txt', 'json']) {
  test(`a saved chat is exported as ${format} the way the server lets it out`, async () => {
    const { page, asked, saved } = exportingPage();
    await page.exportChat(format);
    if (format !== 'txt') await page.downloadChat({ id: 'chat-1' }, format);
    assert.deepEqual([...new Set(asked)], ['/api/chat/sessions/chat-1/export']);
    assert.ok(saved.length && saved.every(text => text.includes('hello') && !text.includes('4111')));
  });
}

test('a chat that is not saved is exported from the page', async () => {
  const { page, asked, saved } = exportingPage({ currentSessionId: null });
  await page.exportChat('txt');
  assert.deepEqual([asked, saved.length], [[], 1]);
  assert.match(saved[0], /card 4111/);
});

test('an export the server refuses is told and saves no file', async () => {
  const toasts = [];
  const { page, saved } = exportingPage({ showToast: text => toasts.push(text), apiJson: async () => { throw new Error('no access'); } });
  await page.exportChat('md');
  assert.deepEqual([toasts, saved], [['not exported: no access'], []]);
});

test('a rating says from which saved chat it is, so the server can look for blocked messages', async () => {
  const sent = [];
  const logic = require('../../static/artyLiveLogic.js');
  const page = newPage({ $: () => new PageElement(), messages: CHAT.slice(), withoutCutOffNote: text => text, persistSession: async () => {},
    fetch: async (url, options) => { sent.push([url, JSON.parse(options.body)]); return { ok: true, json: async () => ({ id: 7 }) }; },
    ...logic });
  page.load('artyLive.js');
  page.artyRatingTarget = () => true;
  page.messages[1].rating = 1;
  page.syncArtyRating(page.messages[1]);
  page.currentSessionId = 'another chat';
  await vm.runInContext('artyRatingQueue', page);
  assert.deepEqual(sent, [['/api/arty-live/ratings', { reply: 'hi', rating: 'up', message: 'hello', session_id: 'chat-1' }]]);
});
