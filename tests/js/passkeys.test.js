'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const STATIC = path.join(__dirname, '..', '..', 'static');
const logic = require(path.join(STATIC, 'passkeyLogic.js'));

const SITE = 'https://starfire.example.com';
const GOOD_BROWSER = { secure: true, supported: true, origin: SITE };
const GOOD_STATUS = { available: true, origin: SITE, detail: '' };

function bytes(...values) {
  return Uint8Array.from(values).buffer;
}

test('bytes survive the trip through base64url without padding', () => {
  const every = Uint8Array.from({ length: 256 }, (_, index) => index);
  const text = logic.passkeyBytesToText(every.buffer);
  assert.match(text, /^[A-Za-z0-9_-]+$/);
  assert.deepEqual(logic.passkeyTextToBytes(text), every);
  assert.equal(logic.passkeyBytesToText(bytes(255, 239)), '_-8');
});

test('each reason passkeys cannot work here has a plain message', () => {
  assert.equal(logic.passkeyProblem(GOOD_BROWSER, GOOD_STATUS), '');
  assert.equal(logic.passkeyProblem({ ...GOOD_BROWSER, secure: false }, null), logic.PASSKEYS_NEED_HTTPS);
  assert.equal(logic.passkeyProblem({ ...GOOD_BROWSER, supported: false }, GOOD_STATUS), logic.PASSKEYS_NEED_BROWSER);
  assert.equal(logic.passkeyProblem(GOOD_BROWSER, { available: false, detail: 'off' }), 'off');
  assert.match(logic.passkeyProblem({ ...GOOD_BROWSER, origin: 'https://other.example' }, GOOD_STATUS), /only work at https:\/\/starfire/);
});

test('without PUBLIC_BASE_URL a public address tells the admin what to set', () => {
  const unset = { available: true, origin: 'http://localhost:8080', detail: '', address_is_set: false };
  const shown = logic.passkeyProblem(GOOD_BROWSER, unset);
  assert.match(shown, /admin/);
  assert.match(shown, /PUBLIC_BASE_URL=https:\/\/starfire\.example\.com/);
  assert.doesNotMatch(shown, /localhost/);
  assert.match(logic.passkeyProblem({ ...GOOD_BROWSER, origin: 'http://127.0.0.1:8080' }, unset), /only work at http:\/\/localhost:8080/);
  assert.match(logic.passkeyProblem(GOOD_BROWSER, { ...unset, address_is_set: true, origin: 'https://other.example' }), /only work at https:\/\/other/);
  assert.equal(logic.passkeyProblem({ ...GOOD_BROWSER, origin: unset.origin }, unset), '');
});

test('options become bytes for the browser and answers become text for the server', () => {
  const made = logic.passkeyCreationOptions({
    challenge: 'AQI', user: { id: 'Aw', name: 'sam' }, excludeCredentials: [{ type: 'public-key', id: 'BA' }], timeout: 5,
  });
  assert.deepEqual([...made.challenge, ...made.user.id, ...made.excludeCredentials[0].id], [1, 2, 3, 4]);
  assert.equal(made.user.name, 'sam');
  assert.deepEqual([...logic.passkeyRequestOptions({ challenge: 'AQI' }).challenge], [1, 2]);
  assert.deepEqual(logic.newPasskeyBody({ response: { clientDataJSON: bytes(1), attestationObject: bytes(2) } }, 'Phone'),
    { name: 'Phone', client_data: 'AQ', attestation: 'Ag' });
  const answer = { clientDataJSON: bytes(1), authenticatorData: bytes(2), signature: bytes(3), userHandle: null };
  assert.deepEqual(logic.passkeySignInBody({ rawId: bytes(4), response: answer }),
    { credential_id: 'BA', client_data: 'AQ', authenticator_data: 'Ag', signature: 'Aw', user_handle: '' });
});

test('a cancelled request reads as one', () => {
  assert.match(logic.passkeyErrorText({ name: 'NotAllowedError', message: 'long browser text' }), /cancelled/);
  assert.equal(logic.passkeyErrorText(new Error('from the server')), 'from the server');
});

function element() {
  return {
    hidden: true, disabled: false, textContent: '', value: '', listeners: {},
    addEventListener(name, listener) { this.listeners[name] = listener; },
  };
}

async function loginPage({ secure = true, status = GOOD_STATUS, get } = {}) {
  const elements = { passkeyLogin: element(), passkeyNote: element(), loginForm: element(), loginError: element(), loginSubmit: element() };
  const requests = [];
  const visited = [];
  const location = { origin: SITE, search: '?next=%2Fnotes', replace: address => visited.push(address) };
  const context = {
    document: { getElementById: id => elements[id] }, navigator: { credentials: { get } }, URLSearchParams, Uint8Array,
    btoa, atob, console,
    fetch: async (url, init) => {
      requests.push([init.method, url, init.body && JSON.parse(init.body)]);
      const body = init.method === 'GET' ? status : { challenge: 'AQI', rpId: 'starfire.example.com' };
      return { ok: true, status: 200, json: async () => body };
    },
  };
  context.window = { isSecureContext: secure, PublicKeyCredential: function PublicKeyCredential() {}, navigator: context.navigator, location };
  vm.createContext(context);
  for (const name of ['loginNext.js', 'login.js', 'passkeyLogic.js', 'passkeyLogin.js']) {
    vm.runInContext(fs.readFileSync(path.join(STATIC, name), 'utf8'), context, { filename: name });
  }
  await new Promise(resolve => setImmediate(resolve));
  return { elements, requests, visited };
}

test('the login page offers passkeys only where they work', async () => {
  const usable = await loginPage();
  assert.equal(usable.elements.passkeyLogin.hidden, false);
  assert.equal(usable.elements.passkeyNote.hidden, true);
  const insecure = await loginPage({ secure: false });
  assert.equal(insecure.elements.passkeyLogin.hidden, true);
  assert.equal(insecure.elements.passkeyNote.textContent, logic.PASSKEYS_NEED_HTTPS);
  assert.equal(insecure.elements.passkeyNote.hidden, false);
  assert.deepEqual(insecure.requests, []);
  const elsewhere = await loginPage({ status: { ...GOOD_STATUS, origin: 'http://localhost:8080' } });
  assert.equal(elsewhere.elements.passkeyLogin.hidden, true);
});

test('a passkey login sends the answer and goes on to the wanted page', async () => {
  const response = { clientDataJSON: bytes(1), authenticatorData: bytes(2), signature: bytes(3), userHandle: bytes(5) };
  const page = await loginPage({ get: async () => ({ rawId: bytes(4), response }) });
  await page.elements.passkeyLogin.listeners.click();
  assert.deepEqual(page.requests.at(-1), ['POST', '/api/auth/passkey-login',
    { credential_id: 'BA', client_data: 'AQ', authenticator_data: 'Ag', signature: 'Aw', user_handle: 'BQ' }]);
  assert.deepEqual(page.visited, ['/notes']);
});

test('a cancelled passkey login says so and leaves the page usable', async () => {
  const page = await loginPage({ get: async () => { throw Object.assign(new Error('x'), { name: 'NotAllowedError' }); } });
  await page.elements.passkeyLogin.listeners.click();
  assert.match(page.elements.loginError.textContent, /cancelled/);
  assert.equal(page.elements.passkeyLogin.disabled, false);
  assert.deepEqual(page.visited, []);
});

class FakeElement {
  constructor(tag = 'div') {
    Object.assign(this, { tag, children: [], hidden: false, disabled: false, value: '', className: '', listeners: {}, markup: '', shown: '', parts: {} });
  }

  get textContent() { return this.shown + this.children.map(child => child.textContent).join(' '); }

  set textContent(text) { this.shown = String(text); this.children = []; }

  get innerHTML() { return this.markup; }

  set innerHTML(markup) { this.markup = markup; }

  querySelector(selector) { return (this.parts[selector] ||= new FakeElement()); }

  addEventListener(name, listener) { this.listeners[name] = listener; }

  appendChild(child) { this.children.push(child); }

  replaceChildren(...children) { this.children = children; }

  reset() { this.wasReset = true; }

  focus() { this.focused = true; }
}

function everyMarkup(node) {
  return [node.markup, ...node.children.flatMap(everyMarkup), ...Object.values(node.parts).flatMap(everyMarkup)];
}

async function settingsPage({ answers = {}, create } = {}) {
  const elements = {};
  const requests = [];
  const credentials = { create };
  const context = {
    document: { getElementById: id => (elements[id] ||= new FakeElement()), createElement: tag => new FakeElement(tag) },
    navigator: { credentials }, Uint8Array, btoa, atob, console, showDialog: async () => true,
    fetch: async (url, init) => {
      requests.push([init.method, url, init.body && JSON.parse(init.body)]);
      const answer = answers[`${init.method} ${url}`] ?? (url.endsWith('passkey-login') ? GOOD_STATUS : {});
      const { status = 200, ...body } = typeof answer === 'function' ? answer() : answer;
      return { ok: status < 400, status, json: async () => body };
    },
  };
  context.window = { isSecureContext: true, PublicKeyCredential: function PublicKeyCredential() {}, navigator: context.navigator, location: { origin: SITE } };
  vm.createContext(context);
  for (const name of ['passkeyLogic.js', 'settingsPasskeys.js']) {
    vm.runInContext(fs.readFileSync(path.join(STATIC, name), 'utf8'), context, { filename: name });
  }
  await new Promise(resolve => setImmediate(resolve));
  requests.length = 0;
  return { elements, requests, context };
}

async function submitted(form) {
  form.listeners.submit({ preventDefault() {} });
  for (let turn = 0; turn < 20; turn += 1) await new Promise(resolve => setImmediate(resolve));
}

const HTML_NAME = '<img src=x onerror=alert(1)>';
const LISTED = { id: 'a1', name: HTML_NAME, created: '2026-12-01T10:00:00+00:00', last_used: '' };

test('a passkey name is shown as text and never as HTML', async () => {
  const page = await settingsPage({ answers: { 'GET /api/auth/passkeys': { passkeys: [LISTED] } } });
  page.elements.passkeyPassword.value = 'a password';
  await submitted(page.elements.passkeyConfirmForm);
  const [row] = page.elements.passkeyList.children;
  assert.equal(row.querySelector('.passkey-name').textContent, HTML_NAME);
  assert.ok(everyMarkup(page.elements.passkeyList).every(markup => !markup.includes('onerror')));
});

test('the server checks the name before the device is asked to make a passkey', async () => {
  let asked = 0;
  const page = await settingsPage({
    answers: { 'POST /api/auth/passkeys/options': { status: 400, detail: 'an account can have at most 20 passkeys' } },
    create: async () => { asked += 1; },
  });
  page.elements.passkeyName.value = 'Phone';
  await submitted(page.elements.passkeyAddForm);
  assert.deepEqual(page.requests, [['POST', '/api/auth/passkeys/options', { name: 'Phone' }]]);
  assert.equal(asked, 0);
  assert.match(page.elements.passkeyResult.textContent, /at most 20/);
});

const OLD = { id: 'o', name: 'Old key', created: '2026-01-01T10:00:00+00:00', last_used: '', in_use: false, is_new: false };
const NEW = { ...OLD, id: 'n', name: HTML_NAME, is_new: true };
const IN_USE = { ...OLD, id: 'u', name: 'This phone', last_used: '2026-12-20T10:00:00+00:00', in_use: true };

async function afterPasswordChange(passkeys, answers = {}) {
  const page = await settingsPage({ answers: { 'DELETE /api/auth/passkeys': { removed: 1 }, 'GET /api/auth/passkeys': { passkeys: [] }, ...answers } });
  page.context.showPasswordChanged(passkeys, 'the new password');
  return page;
}

test('after a password change without passkeys the page only says browsers are logged out', async () => {
  const page = await afterPasswordChange([]);
  assert.equal(page.elements.passwordStatus.textContent, 'password changed - other browsers have been logged out');
  assert.equal(page.elements.passwordPasskeys.hidden, true);
});

test('after a password change the page says which passkeys still log in', async () => {
  const page = await afterPasswordChange([OLD, IN_USE]);
  assert.match(page.elements.passwordStatus.textContent, /logged out, but 2 passkeys can still log in/);
  assert.equal(page.elements.passwordPasskeys.hidden, false);
  const metas = page.elements.passwordPasskeysList.children.map(row => row.querySelector('.endpoint-meta').textContent);
  assert.match(metas[0], /added .* never used$/);
  assert.match(metas[1], /last used .* in use here$/);
  assert.equal(page.elements.passwordPasskeysRemove.textContent, 'Remove all but the one in use');
  assert.equal(page.elements.passwordPasskeysRemove.className, 'btn ghost');
  assert.equal(page.elements.passwordPasskeysKeep.className, 'btn send');
  page.elements.passwordPasskeysKeep.onclick();
  assert.equal(page.elements.passwordPasskeys.hidden, true);
  assert.match(page.elements.passwordStatus.textContent, /can still log in/);
  assert.deepEqual(page.requests, []);
});

test('removal is the marked choice when a passkey is newer than the old password', async () => {
  const page = await afterPasswordChange([OLD, NEW]);
  assert.equal(page.elements.passwordPasskeysRemove.className, 'btn danger-fill');
  assert.equal(page.elements.passwordPasskeysRemove.focused, true);
  assert.equal(page.elements.passwordPasskeysKeep.className, 'btn ghost');
  assert.equal(page.elements.passwordPasskeysRemove.textContent, 'Remove all passkeys');
  assert.match(page.elements.passwordPasskeysText.textContent, /added after your old password was set/);
  const row = page.elements.passwordPasskeysList.children[1];
  assert.equal(row.querySelector('.passkey-name').textContent, HTML_NAME);
  assert.match(row.querySelector('.endpoint-meta').textContent, /added after your old password$/);
  assert.ok(everyMarkup(page.elements.passwordPasskeysList).every(markup => !markup.includes('onerror')));
});

test('removing the other passkeys confirms with the new password and says what happened', async () => {
  const page = await afterPasswordChange([NEW, IN_USE]);
  await page.elements.passwordPasskeysRemove.onclick();
  assert.deepEqual(page.requests.slice(0, 2), [
    ['POST', '/api/auth/passkeys/confirm', { password: 'the new password' }], ['DELETE', '/api/auth/passkeys', undefined]]);
  assert.equal(page.elements.passwordStatus.textContent,
    'password changed - other browsers have been logged out and 1 passkey removed; the one in use here was kept');
  assert.equal(page.elements.passwordPasskeys.hidden, true);
});

test('a failed removal never claims the passkeys are gone', async () => {
  const page = await afterPasswordChange([NEW], { 'DELETE /api/auth/passkeys': { status: 500, detail: 'disk trouble' } });
  await page.elements.passwordPasskeysRemove.onclick();
  assert.match(page.elements.passwordStatus.textContent, /password changed, but .*disk trouble.*may still log in/);
  assert.equal(page.elements.passwordPasskeys.hidden, false);
  assert.equal(page.elements.passwordPasskeysRemove.disabled, false);
});

test('with only the passkey in use there is nothing to remove', async () => {
  const page = await afterPasswordChange([IN_USE]);
  assert.match(page.elements.passwordStatus.textContent, /1 passkey can still log in/);
  assert.equal(page.elements.passwordPasskeysRemove.hidden, true);
  assert.match(page.elements.passwordPasskeysText.textContent, /the one you logged in with/);
});

test('passkeys that could not be read are not called gone', async () => {
  const page = await afterPasswordChange(null);
  assert.match(page.elements.passwordStatus.textContent, /could not be checked and may still log in/);
  assert.equal(page.elements.passwordPasskeys.hidden, true);
});

test('the password form hands over to the passkey choice with the new password', async () => {
  const source = fs.readFileSync(path.join(STATIC, 'appState.js'), 'utf8');
  const setUp = source.slice(source.indexOf('function setUpPasswordChange'), source.indexOf('const $ ='));
  const elements = {};
  const handed = [];
  const context = {
    document: { getElementById: id => (elements[id] ||= new FakeElement()) },
    fetch: async () => ({ ok: true, json: async () => ({ ok: true, passkeys: [OLD] }) }),
    showToast() {}, showPasswordChanged: (...given) => handed.push(given),
  };
  vm.createContext(context);
  vm.runInContext(setUp, context);
  context.setUpPasswordChange({ email: 'sam@example.com', role: 'user' });
  context.document.getElementById('newPassword').value = 'the new password';
  await elements.passwordForm.listeners.submit({ preventDefault() {} });
  assert.deepEqual(handed, [[[OLD], 'the new password']]);
});
