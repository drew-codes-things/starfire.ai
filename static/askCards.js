'use strict';

const QUESTION_URL = '/api/chat/questions/';
const QUESTION_ANSWER_MAX_CHARS = 4000;
const QUESTION_ANSWERED = 'answered';
const MODEL_ASKS_NOTE = 'This question was written by the model, not by starfire. It never needs a password, code or key, ' +
  'so do not type one here. Your answer approves nothing.';
const OUTSIDE_CONTENT_NOTE = 'This chat holds outside content (a web page, search result, email, document or tool result) ' +
  'that may be trying to steer the model. Be careful with what you answer.';
const ANSWER_KEPT_NOTE = '(This reply ended before its text was written. Your answer to its question is kept.)';

function questionOutcome(status, answer) {
  if (status === QUESTION_ANSWERED) return 'you answered: ' + answer;
  return 'this question expired without an answer';
}

function wasAnswered(question) {
  return !!question && question.status === QUESTION_ANSWERED
    && [question.question, question.answer].every(text => typeof text === 'string' && text.trim());
}

function answerAsMessages({ question, answer }) {
  return [{ role: 'assistant', content: question }, { role: 'user', content: answer }];
}

function withAnswersTold(list) {
  return list.flatMap(message => message.role === 'assistant' && wasAnswered(message.question)
    ? [...answerAsMessages(message.question), message] : [message]);
}

function requestToRepeat(asked, reply) {
  if (!wasAnswered(reply.question)) return { before: [], text: asked.content };
  const [question, answer] = answerAsMessages(reply.question);
  return { before: [asked, question], text: answer.content };
}

function questionElement(doc, tag, className, text) {
  const element = doc.createElement(tag);
  element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function createQuestionCard({ doc, data, send }) {
  const card = questionElement(doc, 'div', 'question-card');
  card.setAttribute('role', 'group');
  const heading = questionElement(doc, 'div', 'question-heading', 'the model asks');
  const notes = [questionElement(doc, 'p', 'question-note', MODEL_ASKS_NOTE)];
  if (data.untrusted === true) notes.push(questionElement(doc, 'p', 'question-note question-outside', OUTSIDE_CONTENT_NOTE));
  const question = questionElement(doc, 'p', 'question-text', data.question);
  question.id = 'question-' + data.id;
  card.setAttribute('aria-labelledby', question.id);
  const status = questionElement(doc, 'p', 'question-status');
  status.setAttribute('role', 'status');

  const form = questionElement(doc, 'form', 'question-form');
  const choices = questionElement(doc, 'div', 'question-choices');
  const field = questionElement(doc, 'textarea', 'question-answer');
  field.rows = 2;
  field.maxLength = QUESTION_ANSWER_MAX_CHARS;
  field.setAttribute('aria-label', 'Your answer');
  field.setAttribute('aria-describedby', question.id);
  const submit = questionElement(doc, 'button', 'question-submit', 'send answer');
  submit.type = 'submit';
  const controls = [field, submit];
  let sending = false;

  const setDisabled = disabled => controls.forEach(control => { control.disabled = disabled; });
  const answer = async text => {
    if (sending || !text.trim()) return;
    sending = true;
    setDisabled(true);
    status.textContent = 'sending your answer';
    const failure = await send(data, text);
    if (!failure) return;
    sending = false;
    setDisabled(false);
    status.textContent = failure;
  };

  for (const choice of data.choices || []) {
    const button = questionElement(doc, 'button', 'question-choice', choice);
    button.type = 'button';
    button.onclick = () => answer(choice);
    controls.push(button);
    choices.appendChild(button);
  }
  form.onsubmit = event => {
    event.preventDefault();
    return answer(field.value);
  };
  field.onkeydown = event => {
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    answer(field.value);
  };

  if (choices.childNodes.length) form.appendChild(choices);
  form.appendChild(field);
  form.appendChild(submit);
  card.appendChild(heading);
  notes.forEach(note => card.appendChild(note));
  card.appendChild(question);
  if (data.expires_at) {
    const until = new Date(data.expires_at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    status.textContent = 'waiting for your answer until ' + until;
  }
  card.appendChild(form);
  card.appendChild(status);

  return {
    card,
    focus() { field.focus(); },
    close(state, given) {
      form.remove();
      status.textContent = questionOutcome(state, given);
    },
  };
}

function answeredQuestionElement(doc, record) {
  const block = questionElement(doc, 'div', 'question-card');
  block.appendChild(questionElement(doc, 'div', 'question-heading', 'the model asked'));
  block.appendChild(questionElement(doc, 'p', 'question-text', String(record.question ?? '')));
  block.appendChild(questionElement(doc, 'p', 'question-status',
    questionOutcome(record.status, String(record.answer ?? ''))));
  return block;
}

async function postAnswer(post, data, answer) {
  try {
    const response = await post(`${QUESTION_URL}${encodeURIComponent(data.id)}/answer`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: data.session_id, answer }),
    });
    if (response.ok) return '';
    const { detail } = await response.json().catch(() => ({}));
    return typeof detail === 'string' && detail ? detail : 'your answer was not accepted';
  } catch (_) {
    return 'could not send your answer, try again';
  }
}

const openQuestions = new Map();

function showQuestion(data, onAnswered = () => {}) {
  if (openQuestions.has(data.id)) return showOpenQuestions();
  const send = async (asked, text) => {
    const failure = await postAnswer(fetch, asked, text);
    if (!failure) onAnswered({ question_closed: { id: asked.id, status: QUESTION_ANSWERED, answer: text.trim() } });
    return failure;
  };
  const view = createQuestionCard({ doc: document, data, send });
  openQuestions.set(data.id, view);
  showOpenQuestions();
  const focused = document.activeElement;
  if (!focused || focused === document.body || focused === els.input) view.focus();
}

function showOpenQuestions() {
  if (!openQuestions.size) return;
  const welcome = $('welcome');
  if (welcome) welcome.remove();
  openQuestions.forEach(view => els.output.appendChild(view.card));
  els.output.scrollTop = els.output.scrollHeight;
}

function closeQuestion({ id, status, answer }) {
  const view = openQuestions.get(id);
  if (!view) return;
  openQuestions.delete(id);
  view.close(status, answer);
}

function forgetOpenQuestions() {
  openQuestions.forEach(view => view.card.remove());
  openQuestions.clear();
}

function noteQuestionOnRecord(record, event) {
  if (event.question) {
    const { id, question, choices } = event.question;
    record.question = { id, question, choices, status: 'expired', answer: '' };
  } else if (event.question_closed && record.question && record.question.id === event.question_closed.id) {
    record.question = { ...record.question, status: event.question_closed.status, answer: event.question_closed.answer };
  }
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    MODEL_ASKS_NOTE, OUTSIDE_CONTENT_NOTE, ANSWER_KEPT_NOTE,
    createQuestionCard, answeredQuestionElement, postAnswer, noteQuestionOnRecord, questionOutcome, wasAnswered,
    withAnswersTold, requestToRepeat,
  };
}
