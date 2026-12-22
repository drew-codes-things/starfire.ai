'use strict';

const appKeyEls = {
  form: document.getElementById('appKeyForm'), name: document.getElementById('appKeyName'),
  account: document.getElementById('appKeyAccount'), ownToolsRow: document.getElementById('appKeyOwnToolsRow'),
  ownTools: document.getElementById('appKeyOwnTools'), areas: document.getElementById('appKeyAreas'),
  modelChoice: document.getElementById('appKeyModelChoice'),
  models: document.getElementById('appKeyModels'), dailyLimit: document.getElementById('appKeyDailyLimit'),
  expiryDays: document.getElementById('appKeyExpiryDays'), submit: document.getElementById('createAppKeyBtn'),
  result: document.getElementById('appKeyResult'), shown: document.getElementById('appKeyShown'),
  secret: document.getElementById('appKeySecret'), copy: document.getElementById('copyAppKeyBtn'),
  list: document.getElementById('appKeyList'),
};

function appKeyElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function showAppKeyNote(text, kind) {
  appKeyEls.result.textContent = text;
  appKeyEls.result.className = 'settings-hint' + (kind ? ' ' + kind : '');
}

async function appKeyRequest(method, url, body) {
  const r = await fetch(url, {
    method, headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) throw new Error(await failureMessage(r, `failed (${r.status})`));
  return r.json();
}

function appKeyWhen(seconds) {
  return seconds ? new Date(seconds * 1000).toLocaleString() : 'never';
}

function appKeyGrantText(grant) {
  const connection = grant.connection || 'removed connection';
  return grant.model === '*' ? `every model of ${connection}` : `${grant.model} on ${connection}`;
}

let appKeyAreasOffered = [];

function appKeyMeta(key) {
  const parts = [key.account || 'account removed', `made ${appKeyWhen(key.created)}`, `last used ${appKeyWhen(key.last_used)}`,
    `may use: ${keyAreasText(key, appKeyAreasOffered)}`];
  if (key.grants.length) parts.push(key.grants.map(appKeyGrantText).join(', '));
  if (key.allow_own_tools) parts.push('may use Arty');
  if (key.daily_limit) parts.push(`${key.daily_limit} replies a day`);
  if (key.expires) parts.push(`expires ${appKeyWhen(key.expires)}`);
  if (!key.account_open) parts.push('account closed, key refused');
  return parts.join(' · ');
}

function appKeyAreaEditor(key, change) {
  const form = appKeyElement('form', 'app-key-connection');
  const choices = appKeyElement('div');
  const offered = key.grants.length ? appKeyAreasOffered : appKeyAreasOffered.filter(area => area.name !== MODELS_AREA);
  showPermissionChoices(choices, offered, new Set(key.scopes));
  const save = appKeyElement('button', 'btn send', 'Save areas');
  save.type = 'submit';
  const cancel = appKeyElement('button', 'btn ghost', 'Cancel');
  cancel.type = 'button';
  const close = () => { form.remove(); change.setAttribute('aria-expanded', 'false'); change.focus(); };
  cancel.onclick = close;
  const actions = appKeyElement('div', 'settings-row');
  actions.append(save, cancel);
  form.append(choices, actions);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    try {
      const changed = await appKeyRequest('PATCH', `/api/app-keys/${encodeURIComponent(key.id)}`, { scopes: chosenPermissions(choices) });
      showAppKeyNote(`${changed.name} may now use: ${keyAreasText(changed, appKeyAreasOffered)}`, 'ok');
      await refreshAppKeys();
      const changeAgain = document.getElementById(change.id);
      if (changeAgain) changeAgain.focus();
    } catch (e) {
      showAppKeyNote(e.message, 'error');
    }
  });
  return form;
}

function appKeyChangeButton(key, li) {
  const change = appKeyElement('button', 'btn ghost', 'areas');
  change.type = 'button';
  change.id = `appKeyAreas-${key.id}`;
  change.setAttribute('aria-label', `Change the areas of the app key ${key.name}`);
  change.setAttribute('aria-expanded', 'false');
  change.onclick = () => {
    const open = li.querySelector('form');
    if (open) { open.remove(); change.setAttribute('aria-expanded', 'false'); return; }
    li.append(appKeyAreaEditor(key, change));
    change.setAttribute('aria-expanded', 'true');
    const first = li.querySelector('form input');
    if (first) first.focus();
  };
  return change;
}

function appKeyRow(key) {
  const li = appKeyElement('li', 'endpoint-row');
  const label = appKeyElement('span', 'endpoint-label', `${key.name} `);
  label.append(appKeyElement('span', 'endpoint-meta', `${key.shown_start}… · ${appKeyMeta(key)}`));
  const revoke = appKeyElement('button', 'btn ghost', 'revoke');
  revoke.type = 'button';
  revoke.setAttribute('aria-label', `Revoke the app key ${key.name}`);
  revoke.onclick = async () => {
    if (!await confirmRemove(`the app key ${key.name}: apps using it stop at once`)) return;
    try {
      await appKeyRequest('DELETE', `/api/app-keys/${encodeURIComponent(key.id)}`);
      showAppKeyNote(`revoked ${key.name}`, 'ok');
    } catch (e) {
      showAppKeyNote(e.message, 'error');
    }
    refreshAppKeys();
  };
  li.append(label);
  if (key.user_id === currentUser.id) li.append(appKeyChangeButton(key, li));
  li.append(revoke);
  return li;
}

async function refreshAppKeyAccounts() {
  const chosen = appKeyEls.account.value;
  const { users = [] } = currentUser.role === 'admin' ? await appKeyRequest('GET', '/api/auth/users') : { users: [currentUser] };
  appKeyEls.account.replaceChildren(...users.filter(user => !user.disabled).map(user => {
    const option = appKeyElement('option', '', `${user.name} (${user.email}, ${user.role_name || user.role})`);
    option.value = user.id;
    return option;
  }));
  if (chosen && [...appKeyEls.account.options].some(option => option.value === chosen)) appKeyEls.account.value = chosen;
}

function renderAppKeyAreas() {
  const ticked = new Set(appKeyEls.areas.children.length ? chosenPermissions(appKeyEls.areas) : [MODELS_AREA]);
  const offered = areasForAccount(appKeyAreasOffered, appKeyEls.account.value === currentUser.id);
  if (offered.length === 1) ticked.add(offered[0].name);
  showPermissionChoices(appKeyEls.areas, offered, ticked);
  showAppKeyModelChoice();
}

function showAppKeyModelChoice() {
  appKeyEls.modelChoice.hidden = !chosenPermissions(appKeyEls.areas).includes(MODELS_AREA);
}

let appKeyChoices = { admin: false, connections: [] };

function appKeyCheckbox(text, value, dataset) {
  const label = appKeyElement('label', 'theme-toggle');
  const box = appKeyElement('input');
  box.type = 'checkbox';
  box.value = value;
  Object.assign(box.dataset, dataset);
  label.append(box, appKeyElement('span', '', text));
  const row = appKeyElement('div', 'settings-row');
  row.append(label);
  return row;
}

function appKeyConnectionBlock(connection, showOwnTools) {
  if (connection.own_tools && !showOwnTools) return null;
  const block = appKeyElement('div', 'app-key-connection');
  const state = connection.available ? 'available' : 'unavailable';
  block.append(appKeyCheckbox(`Every model of ${connection.label} (${state})`, connection.endpoint_id,
    { endpoint: connection.endpoint_id, every: 'yes' }));
  for (const model of connection.models) {
    if (model.own_tools && !showOwnTools) continue;
    block.append(appKeyCheckbox(model.own_tools ? `${model.name} (Arty, acts as you)` : model.name, model.name,
      { endpoint: connection.endpoint_id }));
  }
  return block;
}

function renderAppKeyModels() {
  appKeyEls.ownToolsRow.hidden = !appKeyChoices.admin;
  if (!appKeyChoices.admin) appKeyEls.ownTools.checked = false;
  const blocks = appKeyChoices.connections.map(c => appKeyConnectionBlock(c, appKeyEls.ownTools.checked)).filter(Boolean);
  appKeyEls.models.replaceChildren(...blocks);
  if (!blocks.length) appKeyEls.models.append(appKeyElement('p', 'settings-hint', 'no connections yet'));
}

async function refreshAppKeyModels() {
  if (!appKeyEls.account.value) return;
  appKeyEls.models.replaceChildren(appKeyElement('p', 'settings-hint', 'loading models…'));
  try {
    appKeyChoices = await appKeyRequest('GET', `/api/app-keys/models/${encodeURIComponent(appKeyEls.account.value)}`);
  } catch (e) {
    appKeyChoices = { admin: false, connections: [] };
    appKeyEls.models.replaceChildren(appKeyElement('p', 'settings-hint error', e.message));
    return;
  }
  renderAppKeyModels();
}

async function refreshAppKeys() {
  if (!holdsAny(currentUser, 'keys.own') || !appKeyEls.list) return;
  try {
    await refreshAppKeyAccounts();
    const { keys = [], areas = [] } = await appKeyRequest('GET', '/api/app-keys');
    appKeyAreasOffered = areas;
    renderAppKeyAreas();
    appKeyEls.list.replaceChildren(...keys.map(appKeyRow));
    if (!keys.length) appKeyEls.list.append(appKeyElement('li', 'settings-hint', 'no app keys yet'));
  } catch (e) {
    appKeyEls.list.replaceChildren(appKeyElement('li', 'settings-hint error', e.message));
  }
  refreshAppKeyModels();
}

function optionalWholeNumber(input, what) {
  const text = input.value.trim();
  if (!text) return null;
  const number = Number(text);
  if (!Number.isInteger(number) || number < 1) throw new Error(`${what} must be a whole number above 0, or empty`);
  return number;
}

function chosenGrants() {
  const ticked = [...appKeyEls.models.querySelectorAll('input:checked')];
  const everyOf = new Set(ticked.filter(box => box.dataset.every).map(box => box.dataset.endpoint));
  return ticked
    .filter(box => box.dataset.every || !everyOf.has(box.dataset.endpoint))
    .map(box => ({ endpoint_id: box.dataset.endpoint, model: box.dataset.every ? '*' : box.value }));
}

function newAppKeyBody() {
  const scopes = chosenPermissions(appKeyEls.areas);
  if (!scopes.length) throw new Error('pick at least one area');
  const usesModels = scopes.includes(MODELS_AREA);
  const grants = usesModels ? chosenGrants() : [];
  if (usesModels && !grants.length) throw new Error('pick at least one connection or model');
  return {
    name: appKeyEls.name.value.trim(), user_id: appKeyEls.account.value, grants, scopes,
    allow_own_tools: usesModels && appKeyChoices.admin && appKeyEls.ownTools.checked,
    daily_limit: optionalWholeNumber(appKeyEls.dailyLimit, 'replies a day'),
    expires_in_days: optionalWholeNumber(appKeyEls.expiryDays, 'days to expiry'),
  };
}

if (appKeyEls.form) {
  appKeyEls.ownTools.addEventListener('change', renderAppKeyModels);
  appKeyEls.account.addEventListener('change', () => { renderAppKeyAreas(); refreshAppKeyModels(); });
  appKeyEls.areas.addEventListener('change', showAppKeyModelChoice);
  appKeyEls.copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(appKeyEls.secret.value);
      showAppKeyNote('copied', 'ok');
    } catch {
      appKeyEls.secret.select();
      showAppKeyNote('select the key and copy it yourself', 'error');
    }
  };
  appKeyEls.form.addEventListener('submit', async event => {
    event.preventDefault();
    appKeyEls.shown.hidden = true;
    appKeyEls.secret.value = '';
    let body;
    try {
      body = newAppKeyBody();
    } catch (e) {
      showAppKeyNote(e.message, 'error');
      return;
    }
    if (!body.name || !body.user_id) { showAppKeyNote('give the key a name and pick an account', 'error'); return; }
    appKeyEls.submit.disabled = true;
    try {
      const made = await appKeyRequest('POST', '/api/app-keys', body);
      appKeyEls.secret.value = made.key;
      appKeyEls.shown.hidden = false;
      appKeyEls.name.value = '';
      showAppKeyNote(`made ${made.name}: copy the key now, starfire cannot show it again`, 'ok');
      refreshAppKeys();
    } catch (e) {
      showAppKeyNote(e.message, 'error');
    } finally {
      appKeyEls.submit.disabled = false;
    }
  });
}
