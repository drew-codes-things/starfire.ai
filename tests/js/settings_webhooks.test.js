'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const STATIC = path.join(__dirname, '..', '..', 'static');
const EVENTS = [{ name: 'chat.created', label: 'New chat' }, { name: 'model.error', label: 'Model error' }];
const SECRET = 'whsec_made-up';
const SAVED = {
  id: 'w1', name: '<b>Home</b>', url: 'https://hooks.example.com/in', events: ['chat.created'], enabled: true,
  include_private_text: false, allow_private_address: false,
};

class FakeElement {
  constructor(tag = 'div') {
    this.tag = tag;
    this.children = [];
    this.attributes = {};
    this.listeners = {};
    this.textContent = '';
    this.value = '';
    this.hidden = false;
    this.checked = false;
  }
  append(...children) { children.forEach(child => { child.parent = this; this.children.push(child); }); }
  replaceChildren(...children) { this.children = []; this.append(...children); }
  remove() { this.parent.children = this.parent.children.filter(child => child !== this); }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, listener) { this.listeners[name] = listener; }
  focus() {}
  select() {}
  all() { return [this, ...this.children.flatMap(child => child.all())]; }
  querySelector(tag) { return this.all().slice(1).find(element => element.tag === tag) || null; }
  querySelectorAll() { return this.all().filter(element => element.tag === 'input' && element.checked); }
  text() { return this.all().map(element => element.textContent).filter(Boolean).join(' '); }
}

function page(script, { answers = {}, held = ['webhooks.manage', 'analytics.read'], agrees = true } = {}) {
  const elements = new Map();
  const asked = [];
  const context = vm.createContext({
    console, encodeURIComponent, navigator: {},
    currentUser: { permissions: held },
    document: { createElement: tag => new FakeElement(tag) },
    $: id => elements.get(id) || elements.set(id, new FakeElement()).get(id),
    showDialog: async () => agrees,
    confirmRemove: async () => agrees,
    accountRequest: async (method, url, body) => {
      asked.push([method, url, body]);
      const answer = answers[`${method} ${url}`];
      if (answer instanceof Error) throw answer;
      return typeof answer === 'function' ? answer() : answer || {};
    },
  });
  for (const file of ['permissionLogic.js', script]) {
    vm.runInContext(fs.readFileSync(path.join(STATIC, file), 'utf8'), context, { filename: file });
  }
  return { context, asked, element: id => context.$(id) };
}

function webhooksPage(answers = {}, options = {}) {
  return page('settingsWebhooks.js', {
    ...options, answers: { 'GET /api/webhooks': { webhooks: [SAVED], events: EVENTS }, ...answers },
  });
}

function button(made, label) {
  return made.element('webhookList').all().find(element => (element.attributes['aria-label'] || '').startsWith(label));
}

const submit = made => made.element('webhookForm').listeners.submit({ preventDefault() {} });

test('a new webhook starts with nothing ticked and shows its secret once', async () => {
  const made = webhooksPage({ 'POST /api/webhooks': { ...SAVED, secret: SECRET } });
  await made.context.refreshWebhooks();
  made.element('webhookName').value = ' Home ';
  made.element('webhookUrl').value = SAVED.url;
  made.element('webhookEvents').all().find(element => element.value === 'model.error').checked = true;
  await submit(made);
  const [, , body] = made.asked.find(([method]) => method === 'POST');
  assert.deepEqual(JSON.parse(JSON.stringify(body)), {
    name: 'Home', url: SAVED.url, events: ['model.error'], include_private_text: false, allow_private_address: false,
  });
  assert.equal(made.element('webhookSecret').value, SECRET);
  assert.equal(made.element('webhookSecretShown').hidden, false);
  await submit(made);
  assert.equal(made.asked.filter(([method]) => method === 'POST').length, 2);
});

test('changing a webhook fills the form and saves to that webhook', async () => {
  const made = webhooksPage({ 'PATCH /api/webhooks/w1': SAVED });
  await made.context.refreshWebhooks();
  await button(made, 'Change').onclick();
  assert.equal(made.element('webhookUrl').value, SAVED.url);
  made.element('webhookPrivateText').checked = true;
  await submit(made);
  const [, url, body] = made.asked.find(([method]) => method === 'PATCH');
  assert.equal(url, '/api/webhooks/w1');
  assert.deepEqual([[...body.events], body.include_private_text], [['chat.created'], true]);
  assert.equal(made.element('webhookSecretShown').hidden, true);
  assert.equal(made.element('webhookPrivateText').checked, false);
});

test('the test button says what came back', async () => {
  const answers = { 'POST /api/webhooks/w1/test': { state: 'failed', problem: 'it answered 500' } };
  const made = webhooksPage(answers);
  await made.context.refreshWebhooks();
  await button(made, 'Send a test').onclick();
  assert.match(made.element('webhookResult').textContent, /did not arrive: it answered 500/);
  answers['POST /api/webhooks/w1/test'] = { state: 'delivered', status: 204 };
  const again = webhooksPage(answers);
  await again.context.refreshWebhooks();
  await button(again, 'Send a test').onclick();
  assert.match(again.element('webhookResult').textContent, /answered 204/);
});

test('the log opens with the deliveries and closes again', async () => {
  const made = webhooksPage({ 'GET /api/webhooks/w1/deliveries': { deliveries: [
    { created: '2026-12-23T10:00:00Z', event: 'chat.created', state: 'failed', attempts: 5, status: 500, problem: 'it answered 500', next_try: '' },
  ] } });
  await made.context.refreshWebhooks();
  await button(made, 'Show the deliveries').onclick();
  assert.match(made.element('webhookList').text(), /New chat · failed · 5 tries · it answered 500/);
  await button(made, 'Show the deliveries').onclick();
  assert.doesNotMatch(made.element('webhookList').text(), /5 tries/);
});

test('a refused address is shown and nothing is deleted without a yes', async () => {
  const made = webhooksPage({ 'POST /api/webhooks': new Error('private address') }, { agrees: false });
  await made.context.refreshWebhooks();
  await submit(made);
  assert.equal(made.element('webhookResult').textContent, 'private address');
  assert.equal(made.element('saveWebhookBtn').disabled, false);
  await button(made, 'Delete').onclick();
  await button(made, 'Make a new secret').onclick();
  assert.deepEqual(made.asked.map(([method]) => method), ['GET', 'POST']);
});

const FIGURES = { replies: 2, input_tokens: 10, output_tokens: 20, errors: 1 };
const REPORT = {
  totals: FIGURES, unreadable_accounts: 1,
  by_model: [{ model: '<img src=x>', ...FIGURES }], by_day: [{ day: '2026-12-23', ...FIGURES }],
};

test('the analytics show totals, models and days as text', async () => {
  const made = page('settingsAnalytics.js', { answers: { 'GET /api/analytics?days=7': REPORT } });
  made.element('analyticsDays').value = '7';
  await made.context.refreshAnalytics();
  assert.equal(made.element('analyticsTotals').textContent, '2 replies · 10 tokens in · 20 tokens out · 1 errors');
  assert.equal(made.element('analyticsModels').text(), '<img src=x> 2 10 20 1');
  assert.equal(made.element('analyticsByDay').text(), '2026-12-23 2 10 20 1');
  assert.match(made.element('analyticsProblem').textContent, /1 account could not be read/);
});

test('a slow answer for an earlier period does not replace the newer one', async () => {
  let answerFirst;
  const made = page('settingsAnalytics.js', { answers: {
    'GET /api/analytics?days=90': () => new Promise(resolve => { answerFirst = resolve; }),
    'GET /api/analytics?days=7': REPORT,
  } });
  made.element('analyticsDays').value = '90';
  const first = made.context.refreshAnalytics();
  made.element('analyticsDays').value = '7';
  await made.context.refreshAnalytics();
  answerFirst({ ...REPORT, totals: { ...FIGURES, replies: 999 } });
  await first;
  assert.match(made.element('analyticsTotals').textContent, /^2 replies/);
});

test('an account without the right asks the server for nothing', async () => {
  const webhooks = webhooksPage({}, { held: [] });
  await webhooks.context.refreshWebhooks();
  const analytics = page('settingsAnalytics.js', { held: [] });
  await analytics.context.refreshAnalytics();
  assert.deepEqual([webhooks.asked, analytics.asked], [[], []]);
});
