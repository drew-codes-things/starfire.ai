'use strict';

const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');

const cards = require(path.join(__dirname, '..', '..', 'static', 'askCards.js'));
const { newPage } = require('./page_scripts.js');

class FakeElement {
  constructor(tag) {
    this.tag = tag;
    this.childNodes = [];
    this.attributes = {};
    this.textContent = '';
    this.value = '';
  }

  appendChild(child) { child.parent = this; this.childNodes.push(child); return child; }
  remove() { this.parent.childNodes = this.parent.childNodes.filter(node => node !== this); }
  setAttribute(name, value) { this.attributes[name] = value; }
  set innerHTML(value) { throw new Error(`innerHTML was set to ${value}`); }
}

const doc = { createElement: tag => new FakeElement(tag) };

function all(node) {
  return [node, ...node.childNodes.flatMap(all)];
}

const HOSTILE = '<img src=x onerror=alert(1)>';
const DATA = { id: 'q1', session_id: 'chat-1', question: HOSTILE, choices: [HOSTILE, 'blue'] };

function card(send) {
  const view = cards.createQuestionCard({ doc, data: DATA, send });
  const nodes = all(view.card);
  const find = tag => nodes.filter(node => node.tag === tag);
  return { view, nodes, buttons: find('button'), field: find('textarea')[0], form: find('form')[0] };
}

test('the question and its choices are shown as text, never as markup', () => {
  const { nodes, buttons } = card(async () => '');
  assert.strictEqual(nodes.filter(node => node.textContent === HOSTILE).length, 2);
  assert.ok(!nodes.some(node => node.tag === 'img'));
  assert.strictEqual(buttons[0].textContent, HOSTILE);
});

test('the card is named by its question, the field has a label and the status is announced', () => {
  const { view, nodes, field } = card(async () => '');
  const question = nodes.find(node => node.id === 'question-q1');
  assert.strictEqual(view.card.attributes['aria-labelledby'], question.id);
  assert.strictEqual(field.attributes['aria-label'], 'Your answer');
  assert.ok(nodes.some(node => node.attributes.role === 'status'));
});

test('every control is a real button or field, so the keyboard reaches it', () => {
  const { buttons } = card(async () => '');
  assert.deepStrictEqual(buttons.map(button => button.type).sort(), ['button', 'button', 'submit']);
});

test('one answer is sent however many times it is pressed', async () => {
  const sent = [];
  const { buttons } = card(async (asked, text) => { sent.push(text); return ''; });
  const blue = buttons.find(button => button.textContent === 'blue');
  await Promise.all([blue.onclick(), blue.onclick()]);
  assert.deepStrictEqual(sent, ['blue']);
  assert.ok(buttons.every(button => button.disabled));
});

test('Enter sends the typed answer, Shift+Enter and blank answers do not', async () => {
  const sent = [];
  const { field } = card(async (asked, text) => { sent.push(text); return ''; });
  const press = extra => field.onkeydown({ key: 'Enter', preventDefault() {}, ...extra });
  field.value = '   ';
  press();
  field.value = 'teal';
  press({ shiftKey: true });
  press();
  assert.deepStrictEqual(sent, ['teal']);
});

test('a refused answer is explained and can be tried again', async () => {
  const replies = ['that was declined', ''];
  const { nodes, form, field } = card(async () => replies.shift());
  field.value = 'x';
  await form.onsubmit({ preventDefault() {} });
  assert.ok(nodes.some(node => node.textContent === 'that was declined'));
  assert.strictEqual(field.disabled, false);
  await form.onsubmit({ preventDefault() {} });
  assert.strictEqual(replies.length, 0);
});

test('closing the card removes the controls and says what happened', () => {
  const { view } = card(async () => '');
  view.close('expired', '');
  const after = all(view.card);
  assert.ok(!after.some(node => node.tag === 'button' || node.tag === 'textarea'));
  assert.ok(after.some(node => node.textContent === 'this question expired without an answer'));
});

test('a saved question is shown as text with its answer', () => {
  const block = cards.answeredQuestionElement(doc, { question: HOSTILE, status: 'answered', answer: HOSTILE });
  const shown = all(block).map(node => node.textContent);
  assert.ok(shown.includes(HOSTILE));
  assert.ok(shown.includes('you answered: ' + HOSTILE));
});

test('the answer goes to the question with its chat, and a refusal is returned as words', async () => {
  const calls = [];
  const post = async (url, options) => {
    calls.push([url, JSON.parse(options.body)]);
    return { ok: false, json: async () => ({ detail: 'that question was already answered' }) };
  };
  assert.strictEqual(await cards.postAnswer(post, DATA, 'blue'), 'that question was already answered');
  assert.deepStrictEqual(calls, [['/api/chat/questions/q1/answer', { session_id: 'chat-1', answer: 'blue' }]]);
});

test('the reply remembers its question and the answer to it', () => {
  const record = {};
  cards.noteQuestionOnRecord(record, { question: DATA });
  cards.noteQuestionOnRecord(record, { question_closed: { id: 'other', status: 'answered', answer: 'no' } });
  assert.strictEqual(record.question.status, 'expired');
  cards.noteQuestionOnRecord(record, { question_closed: { id: 'q1', status: 'answered', answer: 'blue' } });
  assert.strictEqual(record.question.answer, 'blue');
});

test('Enter that only picks a word while composing does not send the answer', () => {
  const sent = [];
  const { field } = card(async (asked, text) => { sent.push(text); return ''; });
  field.value = 'にほん';
  field.onkeydown({ key: 'Enter', isComposing: true, preventDefault() {} });
  assert.deepStrictEqual(sent, []);
});

test('the card says that the model asks and never needs a password, code or key', () => {
  const shown = card(async () => '').nodes.map(node => node.textContent);
  assert.ok(shown.includes(cards.MODEL_ASKS_NOTE));
  assert.match(cards.MODEL_ASKS_NOTE, /model/);
  assert.match(cards.MODEL_ASKS_NOTE, /password, code or key/);
});

test('a question asked in a chat with outside content is marked, any other is not', () => {
  const shown = data => all(cards.createQuestionCard({ doc, data, send: async () => '' }).card).map(node => node.textContent);
  assert.ok(shown({ ...DATA, untrusted: true }).includes(cards.OUTSIDE_CONTENT_NOTE));
  assert.ok(!shown(DATA).includes(cards.OUTSIDE_CONTENT_NOTE));
});

test('no part of the card has the look of a real approval', () => {
  const { nodes } = card(async () => '');
  const classes = nodes.flatMap(node => (node.className || '').split(' '));
  for (const approvalClass of ['diff-card', 'diff-card-actions', 'shell-card', 'send']) {
    assert.ok(!classes.includes(approvalClass), approvalClass);
  }
});

const ANSWERED = { role: 'assistant', content: 'A teal room.',
  question: { id: 'q1', question: 'Which colour?', choices: [], status: 'answered', answer: 'teal' } };

test('an answered question is told as two messages before the reply', () => {
  const told = cards.withAnswersTold([{ role: 'user', content: 'paint' }, ANSWERED]);
  assert.deepStrictEqual(told.map(message => [message.role, message.content]),
    [['user', 'paint'], ['assistant', 'Which colour?'], ['user', 'teal'], ['assistant', 'A teal room.']]);
});

test('a question nobody answered adds no messages', () => {
  const expired = { ...ANSWERED, question: { ...ANSWERED.question, status: 'expired', answer: '' } };
  assert.deepStrictEqual(cards.withAnswersTold([expired]), [expired]);
  assert.deepStrictEqual(cards.withAnswersTold([{ ...ANSWERED, question: null }]).length, 1);
});

test('asking for a reply again keeps the answer that was given for it', () => {
  const asked = { role: 'user', content: 'paint' };
  assert.deepStrictEqual(cards.requestToRepeat(asked, ANSWERED),
    { before: [asked, { role: 'assistant', content: 'Which colour?' }], text: 'teal' });
  assert.deepStrictEqual(cards.requestToRepeat(asked, { role: 'assistant', content: 'done' }), { before: [], text: 'paint' });
});

test('the same question shown twice makes one card, and an ended reply leaves none', () => {
  const page = newPage();
  page.load('askCards.js');
  page.showQuestion(DATA);
  page.showQuestion(DATA);
  const shown = () => page.output.childNodes.length;
  assert.strictEqual(shown(), 1);
  page.forgetOpenQuestions();
  assert.strictEqual(shown(), 0);
  page.showOpenQuestions();
  assert.strictEqual(shown(), 0);
});

test('the page and the server keep an answer under the same note', () => {
  const server = require('node:fs').readFileSync(path.join(__dirname, '..', '..', 'server_configs', 'ask_user.py'), 'utf8');
  assert.ok(server.includes(`ANSWER_KEPT_NOTE = "${cards.ANSWER_KEPT_NOTE}"`));
});
