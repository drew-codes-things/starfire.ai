'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const STATIC = path.join(__dirname, '..', '..', 'static');
const ENTRY = {
  endpoint_id: 'e1', connection: 'Home', model: '<b>house</b>', tool_tier: 'careful', result: null, state: '', problem: '',
  not_checked_because: '',
};
const CHECKED = {
  ...ENTRY, model: 'checked', result: { tool_tier: 'careful', finished: 5, areas: [{ name: 'dates and sums', right: 3, asked: 8 }] },
};
const HOSTED = { ...ENTRY, endpoint_id: 'e2', connection: 'OpenAI', model: 'gpt-made-up', tool_tier: 'full' };
const RULED = { ...ENTRY, model: 'ruled', not_checked_because: 'models under rules are not checked' };

class FakeElement {
  constructor(tag = 'div') {
    Object.assign(this, { tag, children: [], attributes: {}, textContent: '', value: '', hidden: false });
    this.classList = { toggle() {} };
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(name, value) { this.attributes[name] = value; }
  all() { return [this, ...this.children.flatMap(child => child.all())]; }
  text() { return this.all().map(element => element.textContent).filter(Boolean).join(' '); }
}

function page(models, { held = ['connections.manage'], refusal } = {}) {
  const elements = new Map();
  const asked = [];
  const context = vm.createContext({
    currentUser: { permissions: held },
    document: { createElement: tag => new FakeElement(tag) },
    $: id => elements.get(id) || elements.set(id, new FakeElement()).get(id),
    accountRequest: async (method, url, body) => {
      asked.push([method, url, body && { ...body }]);
      if (method === 'POST' && refusal) throw new Error(refusal);
      return method === 'GET' ? { models } : { state: 'waiting' };
    },
  });
  for (const file of ['permissionLogic.js', 'settingsModelChecks.js']) {
    vm.runInContext(fs.readFileSync(path.join(STATIC, file), 'utf8'), context, { filename: file });
  }
  return { context, asked, element: id => context.$(id) };
}

const rows = made => made.element('modelCheckList').children;
const buttonIn = row => row.all().find(element => element.tag === 'button');

test('each model that needs a check has a row with its level, its result and a button', async () => {
  const made = page([ENTRY, CHECKED, HOSTED, RULED]);
  await made.context.refreshModelChecks();
  const [fresh, checked, ruled, ...rest] = rows(made);
  assert.equal(rest.length, 0);
  assert.match(fresh.text(), /<b>house<\/b> .*Home · careful: only looks things up.* · not checked/);
  assert.match(checked.text(), /dates and sums 3 of 8/);
  assert.match(ruled.text(), /models under rules are not checked/);
  assert.equal(buttonIn(fresh).attributes['aria-label'], 'Check <b>house</b> on Home');
  assert.equal(buttonIn(ruled), undefined);
});

test('the button starts the check of that model', async () => {
  const made = page([ENTRY]);
  await made.context.refreshModelChecks();
  await buttonIn(rows(made)[0]).onclick();
  assert.deepEqual(made.asked[1], ['POST', '/api/model-checks', { endpoint_id: 'e1', model: ENTRY.model }]);
  assert.match(made.element('modelCheckResult').textContent, /when it is loaded and nobody is chatting/);
});

test('a hosted model is only checked when an admin picks it', async () => {
  const made = page([HOSTED]);
  await made.context.refreshModelChecks();
  assert.equal(rows(made)[0].textContent, 'no model needs a check');
  assert.equal(made.element('modelCheckOther').children[0].textContent, 'gpt-made-up (OpenAI)');
  made.element('modelCheckOther').value = '0';
  await made.element('checkOtherModelBtn').onclick();
  assert.deepEqual(made.asked[1], ['POST', '/api/model-checks', { endpoint_id: 'e2', model: 'gpt-made-up' }]);
});

test('a running, a waiting and a given up check are said in words', async () => {
  const made = page([{ ...ENTRY, state: 'running' }, { ...ENTRY, state: 'waiting' }, { ...ENTRY, problem: 'too slow' }]);
  await made.context.refreshModelChecks();
  const [running, waiting, given] = rows(made).map(row => row.text());
  assert.match(running, /check running/);
  assert.match(waiting, /waits for a quiet moment/);
  assert.match(given, /the last check was given up: too slow/);
});

test('a refusal is shown and an account without the right asks nothing', async () => {
  const refused = page([ENTRY], { refusal: 'no such model' });
  await refused.context.refreshModelChecks();
  await buttonIn(rows(refused)[0]).onclick();
  assert.equal(refused.element('modelCheckResult').textContent, 'no such model');
  const member = page([ENTRY], { held: [] });
  await member.context.refreshModelChecks();
  assert.equal(member.asked.length, 0);
});

function bannerPage(answer) {
  const source = fs.readFileSync(path.join(STATIC, 'chatSend.js'), 'utf8').replace(/\r\n/g, '\n');
  const start = source.indexOf('async function checkModelToolCapability');
  const code = source.slice(start, source.indexOf('\n}\n', start) + 3);
  const asked = [];
  const context = vm.createContext({
    encodeURIComponent, Set, els: { capabilityWarning: new FakeElement() }, document: { body: new FakeElement() },
    currentModel: () => ({ id: 'house', provider: 'ollama', endpoint_id: 'e1' }), modelHasOwnTools: () => false,
    isAutoModel: () => false, enabledMcpServers: new Set(), enabledBuiltinTools: new Set(['search_web']),
    fetch: async url => { asked.push(url); return { json: async () => answer }; },
  });
  vm.runInContext(code, context);
  return { context, asked, banner: context.els.capabilityWarning };
}

test('the banner asks with the connection and shows the one line of the server', async () => {
  const made = bannerPage({ supports_tools: false, tool_tier: 'none', note: 'house can only chat here.' });
  await made.context.checkModelToolCapability();
  assert.match(made.asked[0], /model=house&endpoint_id=e1$/);
  assert.deepEqual([made.banner.textContent, made.banner.hidden], ['ℹ️ house can only chat here.', false]);
});

test('without a line from the server the banner is as before', async () => {
  const full = bannerPage({ supports_tools: true, tool_tier: 'full', note: '' });
  await full.context.checkModelToolCapability();
  assert.equal(full.banner.hidden, true);
  const small = bannerPage({ supports_tools: true, tool_tier: 'basic', basic_tools: ['search_web'], note: '' });
  await small.context.checkModelToolCapability();
  assert.match(small.banner.textContent, /smaller model.*A good check does not change that/);
});

const WAITS = { ...ENTRY, endpoint_id: 'e3', connection: 'Paid <i>server</i>', state: 'needs_the_button' };

test('one line says how many models wait for the button, and each connection has one button that names the cost', async () => {
  const made = page([{ ...WAITS, model: 'a' }, { ...WAITS, model: 'b' }, { ...WAITS, endpoint_id: 'e4', connection: 'Other', model: 'c' }, ENTRY]);
  await made.context.refreshModelChecks();
  assert.deepEqual([made.element('modelChecksWaiting').textContent, made.element('modelChecksWaiting').hidden],
    ['3 models wait for you to start the check', false]);
  const [paid, other, ...rest] = made.element('modelChecksWaitingButtons').children;
  assert.equal(rest.length, 0);
  assert.equal(paid.textContent, 'Check 2 on Paid <i>server</i> (can cost a little money, about 16,000 to 30,000 tokens)');
  assert.match(other.textContent, /^Check 1 on Other .*about 8,000 to 15,000 tokens/);
  assert.match(rows(made)[0].text(), /check waits for your button/);
  await paid.onclick();
  assert.deepEqual(made.asked[1], ['POST', '/api/model-checks', { endpoint_id: 'e3' }]);
});

test('without a waiting model there is no line and no button', async () => {
  const made = page([ENTRY, CHECKED]);
  await made.context.refreshModelChecks();
  assert.equal(made.element('modelChecksWaiting').hidden, true);
  assert.equal(made.element('modelChecksWaitingButtons').children.length, 0);
});

test('a refused start of the waiting checks is shown', async () => {
  const made = page([WAITS], { refusal: 'endpoint not found' });
  await made.context.refreshModelChecks();
  await made.element('modelChecksWaitingButtons').children[0].onclick();
  assert.equal(made.element('modelCheckResult').textContent, 'endpoint not found');
});

test('a check that was given up and the smaller set of a middle-sized model are said in words', async () => {
  const gaveUp = { ...ENTRY, result: { tool_tier: 'careful', finished: 5, areas: [], was_given_up: true } };
  const middle = { ...ENTRY, tool_tier: 'basic', result: { tool_tier: 'full', finished: 5, areas: [], was_given_up: false } };
  const made = page([gaveUp, middle]);
  await made.context.refreshModelChecks();
  const [first, second] = rows(made).map(row => row.text());
  assert.match(first, /given up after several tries and starts again only by the button/);
  assert.doesNotMatch(first, /checked \d/);
  assert.match(second, /the smaller set of tools, also after a good check \(3 to 12 billion parameters\)/);
});
