'use strict';

const pluginEls = {
  file: $('pluginFile'), preview: $('pluginPreview'), title: $('pluginPreviewTitle'), touches: $('pluginTouches'),
  changes: $('pluginChanges'), install: $('installPluginBtn'), cancel: $('cancelPluginBtn'), result: $('pluginResult'),
  list: $('pluginList'),
};
let pluginToInstall = null;
let pluginAccounts = [];

function pluginElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function showPluginResult(text, kind) {
  pluginEls.result.textContent = text;
  pluginEls.result.className = 'settings-hint' + (kind ? ' ' + kind : '');
}

function pluginWordList(changes) {
  return changes.map(words => pluginElement('li', '', words));
}

function forgetPluginFile() {
  pluginToInstall = null;
  pluginEls.file.value = '';
  pluginEls.preview.hidden = true;
}

async function runPluginAction(action) {
  try {
    await action();
  } catch (e) {
    showPluginResult(e.message, 'error');
  }
}

async function lookAtPluginFile(file) {
  pluginToInstall = null;
  pluginEls.preview.hidden = true;
  showPluginResult('');
  if (!file) return;
  const text = await file.text();
  const { name, version, touches, changes, seen } = await accountRequest('POST', '/api/plugins/check', { file: text });
  pluginToInstall = { file: text, seen };
  pluginEls.title.textContent = `${name} ${version}`;
  pluginEls.touches.textContent = `May change ${touches.join('; ')}.`;
  pluginEls.changes.replaceChildren(...pluginWordList(changes));
  pluginEls.preview.hidden = false;
}

async function installPlugin() {
  if (!pluginToInstall) return;
  const { name } = await accountRequest('POST', '/api/plugins', pluginToInstall);
  forgetPluginFile();
  showPluginResult(`installed ${name}: it is off until you turn it on`, 'ok');
  await refreshPlugins();
}

async function changePlugin(plugin, changes, told) {
  await accountRequest('PATCH', `/api/plugins/${encodeURIComponent(plugin.id)}`, changes);
  showPluginResult(told, 'ok');
  await refreshPlugins();
}

async function removePlugin(plugin) {
  if (!await confirmRemove(`the plugin ${plugin.name}`)) return;
  await accountRequest('DELETE', `/api/plugins/${encodeURIComponent(plugin.id)}`);
  showPluginResult(`removed ${plugin.name}`, 'ok');
  await refreshPlugins();
}

function pluginButton(text, label, action) {
  const button = pluginElement('button', 'btn ghost', text);
  button.type = 'button';
  button.setAttribute('aria-label', label);
  button.onclick = () => runPluginAction(action);
  return button;
}

function pluginAccountName(id) {
  const account = pluginAccounts.find(known => known.id === id);
  return account ? account.name || account.email : 'a deleted account';
}

function pluginAudience(plugin) {
  return plugin.everyone ? 'all accounts' : plugin.account_ids.map(pluginAccountName).join(', ') || 'no accounts';
}

function pluginTick(text, value, ticked) {
  const label = pluginElement('label', 'theme-toggle');
  const box = pluginElement('input');
  box.type = 'checkbox';
  box.value = value;
  box.checked = ticked;
  label.append(box, pluginElement('span', '', text));
  return { label, box };
}

function pluginAccountChoice(plugin) {
  const choice = pluginElement('fieldset', 'permission-group plugin-accounts');
  const everyone = pluginTick('All accounts', '', plugin.everyone);
  const picks = pluginAccounts.map(account =>
    pluginTick(`${account.name || account.email} (${account.email})`, account.id, plugin.account_ids.includes(account.id)));
  const disablePicks = () => picks.forEach(({ box }) => { box.disabled = everyone.box.checked; });
  everyone.box.onchange = disablePicks;
  disablePicks();
  const save = pluginButton('save accounts', `Save the accounts of ${plugin.name}`, () => changePlugin(plugin, {
    everyone: everyone.box.checked, account_ids: picks.filter(({ box }) => box.checked).map(({ box }) => box.value),
  }, `saved the accounts of ${plugin.name}`));
  choice.append(pluginElement('legend', '', 'Works for'), everyone.label, ...picks.map(({ label }) => label), save);
  return choice;
}

function pluginProblemText(plugin) {
  if (plugin.unusable) return plugin.unusable;
  if (!plugin.problem) return '';
  const { text, at, count } = plugin.problem;
  return `Last error: ${text} (${new Date(at).toLocaleString()}, ${count} in all)`;
}

function pluginRow(plugin, index, plugins) {
  const row = pluginElement('li', 'endpoint-row');
  const label = pluginElement('span', 'endpoint-label', `${index + 1}. ${plugin.name} ${plugin.version} `);
  label.append(pluginElement('span', 'endpoint-meta', `${plugin.enabled ? 'on' : 'off'} · ${pluginAudience(plugin)}`));
  const changes = pluginElement('ul', 'plugin-changes');
  changes.append(...pluginWordList(plugin.changes));
  const accounts = pluginAccountChoice(plugin);
  accounts.hidden = true;
  const chooseAccounts = pluginButton('accounts', `Choose the accounts of ${plugin.name}`, async () => {
    accounts.hidden = !accounts.hidden;
    chooseAccounts.setAttribute('aria-expanded', String(!accounts.hidden));
  });
  chooseAccounts.setAttribute('aria-expanded', 'false');
  const moveTo = (position, words) => () => changePlugin(plugin, { position }, `${plugin.name} now runs ${words}`);
  const up = pluginButton('up', `Run ${plugin.name} earlier`, moveTo(index - 1, 'earlier'));
  const down = pluginButton('down', `Run ${plugin.name} later`, moveTo(index + 1, 'later'));
  up.disabled = index === 0;
  down.disabled = index === plugins.length - 1;
  const turn = plugin.enabled ? 'off' : 'on';
  row.append(label, up, down, chooseAccounts,
    pluginButton(`turn ${turn}`, `Turn ${turn} ${plugin.name}`,
      () => changePlugin(plugin, { enabled: !plugin.enabled }, `${plugin.name} is ${turn}`)),
    pluginButton('remove', `Remove ${plugin.name}`, () => removePlugin(plugin)), changes, accounts);
  if (pluginProblemText(plugin)) row.append(pluginElement('p', 'settings-hint error plugin-problem', pluginProblemText(plugin)));
  return row;
}

async function goOnWithoutMarks(marks) {
  if (!await confirmRemove(`the marks of blocked messages of ${marks.account}`)) return;
  await accountRequest('DELETE', `/api/plugins/${encodeURIComponent(marks.id)}`);
  showPluginResult(`the chats of ${marks.account} go on`, 'ok');
  await refreshPlugins();
}

function unreadableMarksRow(marks) {
  const row = pluginElement('li', 'endpoint-row');
  row.append(pluginElement('span', 'endpoint-label', `Blocked messages of ${marks.account}`),
    pluginButton('let these chats go on', `Let the chats of ${marks.account} go on`, () => goOnWithoutMarks(marks)),
    pluginElement('p', 'settings-hint error plugin-problem', marks.problem));
  return row;
}

async function refreshPlugins() {
  if (!holdsAny(currentUser, 'plugins.manage')) return;
  try {
    const { plugins, accounts, notice, unreadable_marks: unreadableMarks = [] } = await accountRequest('GET', '/api/plugins');
    pluginAccounts = accounts;
    const told = notice ? [pluginElement('li', 'settings-hint error', notice)] : [];
    pluginEls.list.replaceChildren(...told, ...unreadableMarks.map(unreadableMarksRow), ...plugins.map(pluginRow));
    if (!plugins.length) pluginEls.list.append(pluginElement('li', 'settings-hint', 'no plugins yet'));
  } catch (e) {
    pluginEls.list.replaceChildren(pluginElement('li', 'settings-hint error', e.message));
  }
}

pluginEls.file.onchange = () => runPluginAction(() => lookAtPluginFile(pluginEls.file.files[0]));
pluginEls.install.onclick = () => runPluginAction(installPlugin);
pluginEls.cancel.onclick = () => { forgetPluginFile(); showPluginResult(''); };
