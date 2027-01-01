'use strict';

const test = require('node:test');
const assert = require('node:assert');

const { PageElement, newPage } = require('./page_scripts.js');

const ASKED = { role: 'user', content: 'paint my room' };
const QUESTION = { id: 'q1', session_id: 'chat-1', question: 'Which colour?', choices: [] };
const ANSWERED = { ...QUESTION, status: 'answered', answer: 'I am 14' };
const MODEL = { id: 'general:14b', endpoint_id: 'e1' };
const settled = (ms = 5) => new Promise(resolve => setTimeout(resolve, ms));

function sendingPage(overrides = {}) {
  const nothing = () => {};
  const element = page => page.document.createElement('div');
  const page = newPage({
    fetch: async () => ({ ok: true, status: 200, json: async () => ({ messages: [] }) }),
    withoutCutOffNote: text => text, isCutOffNote: () => false, sentSeconds: () => null, markdownRender: text => text,
    createReplyTurn: ids => ({ stopped: false, signal: null, replyId: ids.replyId, setReplyId(id) { this.replyId = id; } }),
    showTypingIndicator: () => ({ remove: nothing }), modelDisplayName: model => model.id, autoPickLabel: name => name,
    stopServerSpeech: nothing, callModeActive: () => false, modelHasServerVoice: () => false, setStatus: nothing,
    createReplyMeter: () => ({}), liveChatStats: { follow: nothing, redraw: nothing, stop: nothing },
    hideArtyWait: nothing, watchArtyHeld: nothing, replyRecord: () => ({}), noteText: nothing, noteStep: nothing,
    decorateCodeBlocks: nothing, showInlineMedia: nothing, addActionButtons: nothing, verifyCodeBlocks: nothing,
    tellDesktopTheReplyIsReady: nothing, describeNewSession: nothing,
    appendMessageRow: () => ({ row: element(page), content: element(page), actions: element(page) }),
    createStreamRenderer: () => ({ all: '', push(text) { this.all += text; }, finish: nothing, text() { return this.all; } }),
    $: () => element(page),
    ...overrides,
  });
  page.load('askCards.js', 'replyFollow.js', 'chatSend.js');
  return page;
}

function streamed(...events) {
  return async () => new Response(events.map(event => `data: ${JSON.stringify(event)}\n\n`).join(''));
}

function follow(page, open, turn = { stopped: false, replyId: 'run-1', setReplyId() {} }) {
  page.messages = [ASKED];
  return page.streamReply({ turn, model: MODEL, aiIdx: 1, startsNewChat: false, open,
    giveBack: () => { page.messages = []; } });
}

test('an answer given in the card is sent with every later message', () => {
  const page = sendingPage();
  const sent = page.apiMessages([ASKED, { role: 'assistant', content: 'done', question: ANSWERED }, { role: 'user', content: 'go on' }]);
  assert.deepStrictEqual(Array.from(sent, message => [message.role, message.content]), [
    ['user', 'paint my room'], ['assistant', 'Which colour?'], ['user', 'I am 14'], ['assistant', 'done'], ['user', 'go on']]);
});

for (const [ending, events] of [
  ['was stopped elsewhere', [{ stopped: true }]],
  ['failed', [{ error: 'the model stopped' }]],
  ['ended without text', [{ done: true }]],
]) {
  test(`an answer is kept when the reply ${ending} before its text`, async () => {
    const page = sendingPage();
    await follow(page, streamed({ question: QUESTION }, { question_closed: ANSWERED }, ...events));
    assert.strictEqual(page.messages.length, 2);
    assert.strictEqual(page.messages[1].question.answer, 'I am 14');
  });
}

test('an answer the server took is kept even when the reply is stopped before the page hears back', async () => {
  const page = sendingPage();
  const turn = { stopped: false, replyId: 'run-1', setReplyId() {} };
  const open = async () => {
    const frames = new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify({ question: QUESTION })}\n\n`));
        setTimeout(async () => {
          const card = page.output.childNodes[0];
          const field = card.all().find(node => node.tag === 'textarea');
          field.value = ' I am 14 ';
          await card.all().find(node => node.tag === 'form').onsubmit({ preventDefault() {} });
          turn.stopped = true;
          controller.error(Object.assign(new Error('stopped'), { name: 'AbortError' }));
        }, 0);
      },
    });
    return new Response(frames);
  };
  await follow(page, open, turn);
  assert.strictEqual(page.messages[1].question.answer, 'I am 14');
});

test('a card left open goes away with its reply', async () => {
  const page = sendingPage();
  await follow(page, streamed({ question: QUESTION }, { delta: 'done' }, { done: true }));
  assert.ok(!page.output.all().some(node => node.tag === 'form'));
});

test('a refused save says so after the page has caught up, and the note stays', async () => {
  const server = { messages: [ASKED, { role: 'assistant', content: 'from the server' }] };
  const page = sendingPage({
    fetch: async (url, options = {}) => options.method === 'PUT'
      ? { ok: false, status: 409, json: async () => ({}) }
      : { ok: true, status: 200, json: async () => server },
  });
  page.messages = [{ role: 'user', content: 'changed here' }];
  await page.persistSession();
  await settled();
  const shown = page.output.texts();
  assert.deepStrictEqual([...page.messages], server.messages);
  assert.match(shown.at(-1), /your change was not saved/);
  assert.ok(shown.includes('from the server'));
});

for (const opening of ['openSession', 'restoreSession']) {
  test(`${opening} waits for a reply whose checks still run`, async () => {
    const page = sendingPage();
    const watched = [];
    page.fetch = async () => ({ ok: true, status: 200, json: async () => ({ messages: [ASKED], reply_expected: true }) });
    page.setTimeout = callback => watched.push(callback);
    await page[opening]('chat-1');
    assert.strictEqual(watched.length, 1);
  });
}

const PAINTED = { role: 'assistant', content: 'A teal room.', question: { ...QUESTION, status: 'answered', answer: 'teal' } };

test('the open chat is exported as Markdown with the answers in it', async () => {
  const page = sendingPage();
  page.apiJson = async () => ({ title: 'q', messages: [ASKED, PAINTED] });
  const saved = [];
  page.downloadText = (name, text) => saved.push(text);
  page.messages = [ASKED, PAINTED];
  await page.exportChat('md');
  assert.deepStrictEqual(saved, [
    '### user\n\npaint my room\n\n---\n\n### assistant\n\nWhich colour?\n\n---\n\n### user\n\nteal\n\n---\n\n### assistant\n\nA teal room.']);
});

test('a chat downloaded from the sidebar as Markdown has the answers in it', async () => {
  const saved = [];
  const element = new PageElement();
  const page = newPage({ $: () => element, isNarrowScreen: () => false,
    apiJson: async () => ({ title: 'q', messages: [ASKED, PAINTED] }) });
  Object.assign(page.document, { documentElement: element, querySelectorAll: () => [] });
  page.load('askCards.js', 'sidebar.js');
  page.downloadText = (name, text) => saved.push(text);
  await page.downloadChat({ id: 'chat-1' }, 'md');
  assert.match(saved[0], /### assistant\n\nWhich colour\?\n\n---\n\n### user\n\nteal\n/);
});

test('the helper that names a chat is told the answers too', () => {
  const page = newPage({ messages: [ASKED, PAINTED], sentSeconds: () => null, currentSessionId: null });
  page.load('askCards.js', 'helperTasks.js');
  assert.strictEqual(JSON.stringify(page.latestConversation(2)), JSON.stringify([
    { role: 'user', content: 'paint my room' }, { role: 'assistant', content: 'Which colour?' },
    { role: 'user', content: 'teal' }, { role: 'assistant', content: 'A teal room.' }]));
});

test('the regenerate button sends the answer again with its question', async () => {
  const sent = [];
  const page = newPage({ messages: [ASKED, PAINTED], regenerateChoice: () => null, currentModel: () => MODEL,
    regeneratePicksAndRuns: () => false, refuseOfflineModel: async () => false });
  page.load('askCards.js', 'chatMessages.js');
  page.regenerateModelSelect = () => new PageElement('select');
  page.labelActionButton = () => {};
  page.forkSession = async index => { page.messages = page.messages.slice(0, index); };
  page.rerenderAll = () => {};
  page.send = text => sent.push([page.messages.map(message => message.content), text]);
  page.output.querySelectorAll = () => [];
  const actions = new PageElement();
  page.addRegenerateButton(actions, 1);
  await actions.all().find(node => node.tag === 'button').onclick();
  assert.deepStrictEqual(sent.map(([before, text]) => [Array.from(before), text]), [[['paint my room', 'Which colour?'], 'teal']]);
});

test('the page says in plain words that an account change stopped the reply, and keeps the text so far', async () => {
  const page = sendingPage();
  const reason = 'the password of this account was changed, so the reply was stopped';
  await follow(page, streamed({ delta: 'half a reply' }, { error: reason }));
  assert.ok(page.output.texts().includes(reason));
  assert.strictEqual(page.messages[1].content, 'half a reply');
});

test('a request refused because the account changed says so and gives the message back', async () => {
  const page = sendingPage();
  const reason = 'this account was signed out everywhere, so the reply was stopped';
  await follow(page, async () => new Response(JSON.stringify({ detail: reason }), { status: 409 }));
  assert.ok(page.output.texts().includes(reason));
  assert.strictEqual(page.messages.length, 0);
});

const SENTENCE = 'Something went wrong while tiny was answering, so try again in a moment or pick another model.';
const ORIGINAL = '500: the model failed to load';

function shownFailures(page) {
  const shown = [];
  page.printFailure = (sentence, original) => shown.push([sentence, original]);
  return shown;
}

test('a failed reply shows the sentence, hands over the original only when the server sent one, and keeps the text', async () => {
  for (const original of [ORIGINAL, undefined]) {
    const page = sendingPage();
    const shown = shownFailures(page);
    await follow(page, streamed({ delta: 'half a reply' }, { error: SENTENCE, ...(original ? { error_detail: original } : {}) }));
    assert.deepStrictEqual(shown, [[SENTENCE, original]]);
    assert.strictEqual(page.messages[1].content, 'half a reply');
  }
});

test('a model that fails after its tools ran shows why below the reply', async () => {
  const page = sendingPage();
  const shown = shownFailures(page);
  await follow(page, streamed({ delta: 'found two boats' }, { failed_after_tools: SENTENCE, error_detail: ORIGINAL }, { done: true }));
  assert.deepStrictEqual(shown, [[SENTENCE, ORIGINAL]]);
  assert.strictEqual(page.messages[1].content, 'found two boats');
});

test('a picture that was not made shows its sentence and not the name of a tool', async () => {
  const page = sendingPage();
  const shown = shownFailures(page);
  const failure = "ComfyUI can't be reached, so no picture was made. Try again in a few minutes.";
  await follow(page, streamed({ tool_result: { name: 'generate_image', result: 'error: ' + failure, failure } }, { delta: 'sorry' }, { done: true }));
  assert.deepStrictEqual(shown, [[failure, undefined]]);
});

test('a request that failed for an unknown reason claims none, and a reason in plain words is kept', async () => {
  const notReached = 'starfire cannot be reached. Check your connection and try again.';
  const { STARFIRE_FAILED } = require('../../static/uiLogic.js');
  const answers = [
    [async () => { throw new Error(notReached); }, notReached],
    [async () => { throw new TypeError('x is undefined'); }, STARFIRE_FAILED],
    [async () => new Response('<html>Bad Gateway</html>', { status: 502 }), STARFIRE_FAILED],
  ];
  for (const [open, sentence] of answers) {
    const page = sendingPage();
    const shown = shownFailures(page);
    await follow(page, open);
    assert.deepStrictEqual(shown, [[sentence, undefined]]);
  }
});

function replyHoldingCode(language, text) {
  const code = new PageElement('code');
  code.textContent = text;
  code.classList = ['language-' + language];
  const pre = new PageElement('pre');
  pre.querySelector = () => code;
  const content = new PageElement();
  pre.replaceWith = box => content.appendChild(box);
  content.querySelectorAll = selector => (selector === 'pre' ? [pre] : []);
  return content;
}

test('a reply that is picked up again gets its preview button and leaves an open preview alone', async () => {
  const html = '<h1>hello</h1>';
  const content = replyHoldingCode('html', html);
  let closed = 0;
  const page = sendingPage({
    icon: () => '', escapeHtml: text => text,
    appendMessageRow: () => ({ row: new PageElement(), content, actions: new PageElement() }),
  });
  page.load('previewLogic.js', 'previewPanel.js', 'codeBlocks.js');
  page.setCodeStatus = () => {};
  page.closePreview = () => { closed += 1; };
  const opened = [];
  page.openPreview = (kind, lang, text) => opened.push([kind, lang, text]);
  page.beginTurn = ids => ({ stopped: false, signal: null, replyId: ids.replyId, setReplyId() {} });
  page.currentModel = () => MODEL;
  const fetched = [];
  const replay = streamed({ reply: { id: 'run-1', reply_index: 1 } }, { delta: '```html\n' + html }, { delta: '\n```' }, { done: true });
  page.fetch = async url => { fetched.push(url); return url.endsWith('/events') ? replay() : { ok: false, status: 404 }; };
  page.messages = [ASKED];
  page.followRunningReply({ id: 'run-1', reply_index: 1 });
  await settled(50);
  assert.strictEqual(fetched[0], '/api/chat/replies/run-1/events');
  const button = content.all().find(node => node.className === 'preview-btn');
  assert.ok(button);
  (button.onclick || button.listeners.click)();
  assert.deepStrictEqual(opened, [['html', 'html', html]]);
  assert.strictEqual(closed, 0);
});
