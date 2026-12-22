'use strict';

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SCRIPT = path.join(__dirname, '..', '..', 'static', 'taskWatch.js');

function taskWatchPage({ confirms = true, answer = {} } = {}) {
  const elements = {};
  const $ = id => (elements[id] ||= { value: '', checked: false, hidden: false });
  const calls = [];
  const context = vm.createContext({
    $, console, Date, Error,
    location: { origin: 'https://app.example' },
    document: { createElement: () => ({}) },
    settingsEls: { taskCreateResult: $('taskCreateResult') },
    confirmRemove: async () => confirms,
    fetch: async (url, options) => {
      calls.push([url, options.method]);
      return { ok: answer.ok !== false, json: async () => answer.body };
    },
  });
  vm.runInContext(fs.readFileSync(SCRIPT, 'utf8'), context, { filename: 'taskWatch.js' });
  return { context, elements, calls };
}

function rowWithRunButton() {
  const run = { dataset: { act: 'run' }, textContent: 'run now' };
  const added = [];
  return { run, added, querySelector: () => run, appendChild: child => added.push(child) };
}

function filledIn(kind) {
  const page = taskWatchPage();
  page.elements.taskWatchKind.value = kind;
  page.elements.taskWatchUrl.value = ' https://a.example ';
  page.elements.taskWatchField.value = ' data.price ';
  page.elements.taskWatchWeb = { checked: true };
  return page;
}

test('each kind of watch sends only what it uses', () => {
  const sent = kind => JSON.parse(JSON.stringify(filledIn(kind).context.taskWatchBody('daily')));
  assert.deepStrictEqual(sent(''), { schedule: 'daily' });
  assert.deepStrictEqual(sent('page'),
    { schedule: 'daily', watch: { kind: 'page', url: 'https://a.example', field: '', web: true } });
  assert.deepStrictEqual(sent('json'),
    { schedule: 'daily', watch: { kind: 'json', url: 'https://a.example', field: 'data.price', web: true } });
  assert.deepStrictEqual(sent('webhook'),
    { schedule: 'webhook', watch: { kind: 'webhook', url: '', field: 'data.price', web: true } });
});

test('the form shows only the fields the chosen kind uses', () => {
  const { elements } = taskWatchPage();
  const shown = kind => {
    elements.taskWatchKind.value = kind;
    elements.taskWatchKind.onchange();
    return ['taskWatchUrl', 'taskWatchField', 'taskWatchChoices'].filter(id => !elements[id].hidden);
  };
  assert.deepStrictEqual(shown(''), []);
  assert.deepStrictEqual(shown('page'), ['taskWatchUrl', 'taskWatchChoices']);
  assert.deepStrictEqual(shown('json'), ['taskWatchUrl', 'taskWatchField', 'taskWatchChoices']);
  assert.deepStrictEqual(shown('webhook'), ['taskWatchField', 'taskWatchChoices']);
});

test('a page watch shows no field and says when it may use the web', () => {
  const { context } = taskWatchPage();
  const row = rowWithRunButton();
  context.showTaskWatch(row, { kind: 'page', url: 'https://a.example', field: 'data.price', web: true, reason: 'same' }, 't1');
  assert.ok(!row.added[0].textContent.includes('data.price'));
  assert.ok(row.added[0].textContent.includes('may use the web'));
  assert.strictEqual(row.run.textContent, 'check now');
});

test('a webhook offers a new secret and shows it once', async () => {
  const webhook = { path: '/hooks/u/t1', secret: 'fresh-secret' };
  const { context, elements, calls } = taskWatchPage({ answer: { body: { webhook } } });
  const row = rowWithRunButton();
  context.showTaskWatch(row, { kind: 'webhook', hook_path: '/hooks/u/t1', field: 'build.status' }, 't1');
  assert.strictEqual(row.run.dataset.act, 'renew');
  assert.ok(row.added[0].textContent.includes('field build.status'));
  await row.run.onclick();
  assert.deepStrictEqual(calls, [['/api/tasks/t1/webhook-secret', 'POST']]);
  assert.ok(elements.taskCreateResult.textContent.startsWith('renewed.'));
  assert.ok(elements.taskCreateResult.textContent.includes('fresh-secret'));
});

test('a secret is not renewed without a yes, and a refusal is shown', async () => {
  const declined = taskWatchPage({ confirms: false });
  await declined.context.renewWebhookSecret('t1');
  assert.deepStrictEqual(declined.calls, []);
  const refused = taskWatchPage({ answer: { ok: false, body: { detail: 'task not found' } } });
  await refused.context.renewWebhookSecret('t1');
  assert.strictEqual(refused.elements.taskCreateResult.textContent, 'task not found');
});
