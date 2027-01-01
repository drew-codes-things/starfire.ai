'use strict';

const SETTINGS_TAB_LISTS = {
  providers: ['endpointList', 'modelCheckList'],
  tools: ['mcpServerList'],
  memory: ['memoryList'],
  artymemory: ['artyMemoryList', 'artyRecentList'],
  artylater: ['artyLaterList'],
  documents: ['documentList'],
  notes: ['noteTemplateList', 'noteList'],
  automations: ['taskList', 'taskRunList'],
  email: ['emailAccountList', 'ruleList'],
  presets: ['presetList'],
  prompts: ['promptList'],
  localgen: ['workflowList'],
  accounts: ['accountList', 'appKeyList'],
  roles: ['roleList'],
  webhooks: ['webhookList'],
  plugins: ['pluginList'],
};

const SETTINGS_TAB_LOADERS = {
  chats: () => { refreshChatManagement(); },
  usage: () => { refreshUsage(); },
  presets: () => { refreshPresetList(); },
  documents: () => { refreshDocumentList(); },
  prompts: () => { refreshPromptList(); },
  tools: () => { refreshMcpServerList(); refreshMcpRepository(); refreshMcpSignInServices(); },
  memory: () => { refreshMemoryList(); },
  artymemory: () => { refreshArtyMemory(); refreshArtyRecent(); },
  artylater: () => { refreshArtyLater(); },
  notes: () => { refreshNoteList(); refreshNoteTemplateList(); },
  automations: () => { refreshTaskEndpointOptions(); refreshTaskList(); refreshTaskRunList(); },
  email: () => { refreshEmailAccountList(); refreshEmailRules(); },
  providers: () => { refreshEndpointList(); refreshModelChecks(); if (currentUser.role === 'admin') { refreshAutoModelSettings(); refreshSearchServer(); } },
  localgen: () => { refreshLocalGen(); },
  hardware: () => { refreshHardware(); refreshOllamaStatus(); },
  accounts: () => { refreshAccounts(); refreshAppKeys(); },
  roles: () => { refreshRoles(); },
  webhooks: () => { refreshWebhooks(); },
  analytics: () => { refreshAnalytics(); },
  plugins: () => { refreshPlugins(); },
};

function showSettingsTab(tab) {
  settingsEls.tabs.forEach(t => {
    t.classList.toggle('active', t === tab);
    if (t === tab) t.setAttribute('aria-current', 'page'); else t.removeAttribute('aria-current');
  });
  settingsEls.panels.forEach(p => { p.hidden = p.dataset.panel !== tab.dataset.tab; });
  tab.scrollIntoView({ block: 'nearest', inline: 'center' });
  (SETTINGS_TAB_LISTS[tab.dataset.tab] || []).forEach(id => showListLoading(document.getElementById(id)));
  const load = SETTINGS_TAB_LOADERS[tab.dataset.tab];
  if (load) load();
}

function openSettings(tabName) {
  settingsEls.modal.hidden = false;
  if (isNarrowScreen()) setSidebarOpen(false);
  const wanted = typeof tabName === 'string' ? [...settingsEls.tabs].find(t => t.dataset.tab === tabName) : null;
  const tab = wanted || [...settingsEls.tabs].find(t => t.classList.contains('active')) || settingsEls.tabs[0];
  showSettingsTab(tab);
  tab.focus();
  startNoteReminderTimer();
}

function askFor(field, resultEl, text) {
  setHint(resultEl, text, 'error');
  field.focus();
}

function closeSettings() {
  settingsEls.modal.hidden = true;
  stopNoteReminderTimer();
}

els.settingsBtn.onclick        = () => openSettings();
settingsEls.closeBtn.onclick   = closeSettings;
settingsEls.modal.addEventListener('click', e => {
  if (e.target === settingsEls.modal) closeSettings();
});

settingsEls.tabs.forEach(tab => {
  tab.addEventListener('click', () => showSettingsTab(tab));
});

async function refreshEndpointList() {
  try {
    const r = await fetch('/api/model-endpoints');
    const { endpoints = [] } = await r.json();
    settingsEls.endpointList.innerHTML = '';
    if (!endpoints.length) {
      settingsEls.endpointList.innerHTML = '<li class="settings-hint">none configured yet</li>';
      return;
    }
    for (const ep of endpoints) {
      const li = document.createElement('li');
      li.className = 'endpoint-row';
      li.innerHTML =
        `<span class="endpoint-label">${escapeHtml(ep.label || ep.base_url)}</span>` +
        `<span class="endpoint-meta">${escapeHtml(ep.provider)}</span>` +
        `<span class="endpoint-meta endpoint-health"></span>` +
        `<button class="endpoint-remove" type="button" title="Remove" aria-label="Remove">×</button>`;
      const badge = connectionHealthBadge(ep.health, Date.now() / 1000);
      const health = li.querySelector('.endpoint-health');
      health.textContent = badge.text;
      health.classList.add(badge.cls);
      li.querySelector('.endpoint-remove').onclick = async () => {
        if (!await confirmRemove(ep.label || ep.base_url)) return;
        await fetch('/api/model-endpoints/' + ep.id, { method: 'DELETE' });
        await refreshEndpointList();
        await loadModels();
      };
      settingsEls.endpointList.appendChild(li);
    }
  } catch (_) {
    settingsEls.endpointList.innerHTML = '<li class="settings-hint error">failed to load endpoints</li>';
  }
}

const LOCAL_ONLY_ROLES = ['chat', 'code'];
const AUTO_MODEL_ROLE_NAMES = {
  chat: 'Default model',
  code: 'Coding model',
  vision: 'Pictures and video',
  agent: 'Agent (reminders, phone, home)',
};

function setAutoModelResult(text, cls = '') {
  $('autoModelResult').textContent = text;
  $('autoModelResult').className = 'settings-hint' + (cls ? ' ' + cls : '');
}

function automaticRoleText(pick) {
  if (!pick) return 'automatic (no model found)';
  const listed = onlineModels().find(m => m.id === pick.model);
  return `automatic (now ${listed ? modelDisplayName(listed) : shortModelName(pick.model)})`;
}

function autoModelRoleRow(role, view) {
  const row = document.createElement('div');
  row.className = 'settings-row';
  const name = document.createElement('span');
  name.className = 'grow';
  name.textContent = AUTO_MODEL_ROLE_NAMES[role];
  const select = document.createElement('select');
  select.dataset.role = role;
  select.setAttribute('aria-label', `Model Arty Auto uses for ${AUTO_MODEL_ROLE_NAMES[role].toLowerCase()}`);
  select.append(new Option(automaticRoleText(view.picks[role]), ''));
  const choices = autoRoleChoices(onlineModels(), LOCAL_ONLY_ROLES.includes(role) ? view.local_models : null);
  const configured = view.roles[role] || '';
  if (configured && !choices.some(choice => choice.id === configured)) {
    select.append(new Option(`${configured} (not found, so Auto falls back)`, configured));
  }
  for (const choice of choices) select.append(new Option(choice.text, choice.id));
  select.value = configured;
  row.append(name, select);
  return row;
}

function showAutoModelRoles(view) {
  $('autoModelRoles').replaceChildren(...Object.keys(AUTO_MODEL_ROLE_NAMES).map(role => autoModelRoleRow(role, view)));
}

async function refreshAutoModelSettings() {
  try {
    showAutoModelRoles(await apiJson('/api/auto-model'));
  } catch (e) {
    setAutoModelResult('could not load the Auto model settings: ' + e.message, 'error');
  }
}

$('saveAutoModelBtn').onclick = async () => {
  const roles = {};
  $('autoModelRoles').querySelectorAll('select[data-role]').forEach(select => { roles[select.dataset.role] = select.value; });
  try {
    showAutoModelRoles(await apiJson('/api/auto-model', { method: 'PUT', body: { roles } }));
    setAutoModelResult('saved', 'ok');
    await loadModels();
  } catch (e) {
    setAutoModelResult('not saved: ' + e.message, 'error');
  }
};

settingsEls.addOllamaBtn.onclick = async () => {
  try {
    const r = await fetch('/api/hardware/local-server');
    const { ollama_base_url } = await r.json();
    settingsEls.localBaseUrl.value = ollama_base_url || 'http://localhost:11434';
  } catch (_) {
    settingsEls.localBaseUrl.value = 'http://localhost:11434';
  }
  settingsEls.localBaseUrl.focus();
};

async function addScannedServer(item) {
  try {
    const r = await fetch('/api/model-endpoints', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(scanEndpointBody(item)),
    });
    const answer = await r.json().catch(() => ({}));
    return { label: item.label, ok: r.ok, status: r.status, kind: answer.kind, detail: answer.detail };
  } catch (e) {
    return { label: item.label, ok: false, detail: e.message };
  }
}

settingsEls.discoverBtn.onclick = async () => {
  settingsEls.localTestResult.textContent = 'scanning…';
  settingsEls.localTestResult.className = 'settings-hint';
  try {
    const r = await fetch('/api/discover');
    const { found = [] } = await r.json();
    if (!found.length) {
      settingsEls.localTestResult.textContent = 'no local model servers found';
      return;
    }
    const results = [];
    for (const item of found) {
      results.push(await addScannedServer(item));
    }
    const summary = scanSummary(results);
    settingsEls.localTestResult.textContent = summary.text;
    settingsEls.localTestResult.className = 'settings-hint ' + (summary.ok ? 'ok' : 'error');
    await refreshEndpointList();
    await loadModels();
  } catch (e) {
    settingsEls.localTestResult.textContent = 'scan failed: ' + e.message;
    settingsEls.localTestResult.className = 'settings-hint error';
  }
};

settingsEls.testLocalBtn.onclick = async () => {
  const base_url = settingsEls.localBaseUrl.value.trim();
  if (!base_url) return askFor(settingsEls.localBaseUrl, settingsEls.localTestResult, 'Enter the address of the model server first.');
  settingsEls.localTestResult.textContent = 'testing…';
  settingsEls.localTestResult.className = 'settings-hint';
  try {
    const r = await fetch('/api/model-endpoints/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ base_url }),
    });
    const { ok, message } = await r.json();
    settingsEls.localTestResult.textContent = message;
    settingsEls.localTestResult.className = 'settings-hint ' + (ok ? 'ok' : 'error');
  } catch (e) {
    settingsEls.localTestResult.textContent = 'test failed: ' + e.message;
    settingsEls.localTestResult.className = 'settings-hint error';
  }
};

settingsEls.addLocalBtn.onclick = async () => {
  const base_url = settingsEls.localBaseUrl.value.trim();
  if (!base_url) return askFor(settingsEls.localBaseUrl, settingsEls.localTestResult, 'Enter the address of the model server first.');
  try {
    const r = await fetch('/api/model-endpoints', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ base_url, kind: 'ollama' }),
    });
    const answer = await r.json().catch(() => ({}));
    if (!r.ok) {
      throw new Error(answer.detail || 'add failed');
    }
    settingsEls.localTestResult.textContent = addedLocalMessage(answer);
    settingsEls.localTestResult.className = 'settings-hint ok';
    settingsEls.localBaseUrl.value = '';
    await refreshEndpointList();
    await loadModels();
  } catch (e) {
    settingsEls.localTestResult.textContent = e.message;
    settingsEls.localTestResult.className = 'settings-hint error';
  }
};

settingsEls.apiProviderSelect.addEventListener('change', () => {
  const opt = settingsEls.apiProviderSelect.selectedOptions[0];
  settingsEls.apiBaseUrl.value = opt.dataset.url || '';
});
settingsEls.apiBaseUrl.value = settingsEls.apiProviderSelect.selectedOptions[0]?.dataset.url || '';

settingsEls.testApiBtn.onclick = async () => {
  const base_url = settingsEls.apiBaseUrl.value.trim();
  const api_key  = settingsEls.apiKeyInput.value.trim();
  if (!base_url) return askFor(settingsEls.apiBaseUrl, settingsEls.apiTestResult, 'Enter the address of the provider first.');
  settingsEls.apiTestResult.textContent = 'testing…';
  settingsEls.apiTestResult.className = 'settings-hint';
  try {
    const r = await fetch('/api/model-endpoints/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ base_url, api_key: api_key || undefined }),
    });
    const { ok, message } = await r.json();
    settingsEls.apiTestResult.textContent = message;
    settingsEls.apiTestResult.className = 'settings-hint ' + (ok ? 'ok' : 'error');
  } catch (e) {
    settingsEls.apiTestResult.textContent = 'test failed: ' + e.message;
    settingsEls.apiTestResult.className = 'settings-hint error';
  }
};

settingsEls.addApiBtn.onclick = async () => {
  const base_url = settingsEls.apiBaseUrl.value.trim();
  const api_key  = settingsEls.apiKeyInput.value.trim();
  if (!base_url) return askFor(settingsEls.apiBaseUrl, settingsEls.apiTestResult, 'Enter the address of the provider first.');
  const providerName = settingsEls.apiProviderSelect.selectedOptions[0]?.textContent || base_url;
  try {
    const r = await fetch('/api/model-endpoints', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ base_url, api_key: api_key || undefined, kind: 'api-key', label: providerName }),
    });
    if (!r.ok) {
      const { detail } = await r.json().catch(() => ({}));
      throw new Error(detail || 'add failed');
    }
    settingsEls.apiTestResult.textContent = 'added';
    settingsEls.apiTestResult.className = 'settings-hint ok';
    settingsEls.apiKeyInput.value = '';
    await refreshEndpointList();
    await loadModels();
  } catch (e) {
    settingsEls.apiTestResult.textContent = e.message;
    settingsEls.apiTestResult.className = 'settings-hint error';
  }
};

async function refreshMcpServerList() {
  try {
    const r = await fetch('/api/mcp/servers');
    const { servers = [] } = await r.json();
    settingsEls.mcpServerList.innerHTML = '';
    if (!servers.length) {
      settingsEls.mcpServerList.innerHTML = '<li class="settings-hint">none configured yet</li>';
      return;
    }

    const liveIds = new Set(servers.map(s => s.id));
    for (const id of [...enabledMcpServers]) if (!liveIds.has(id)) enabledMcpServers.delete(id);
    saveEnabledMcpServers();

    for (const s of servers) {
      const li = document.createElement('li');
      li.className = 'endpoint-row';
      const checked = enabledMcpServers.has(s.id) ? 'checked' : '';
      const state = mcpServerState(s);
      li.innerHTML =
        `<label class="theme-toggle"><input type="checkbox" ${checked} /></label>` +
        `<span class="endpoint-label">${escapeHtml(s.name)}</span>` +
        `<span class="endpoint-meta mcp-state-${state.kind}">${s.transport && s.transport !== 'stdio' ? escapeHtml(s.url) + ' · ' : ''}${escapeHtml(state.text)}${s.secrets_missing ? ' · secret missing, remove and add it again' : ''}</span>` +
        (s.needs_sign_in ? '<button class="btn ghost admin-only mcp-sign-in-again" type="button">Sign in again</button>' : '') +
        `<button class="endpoint-remove admin-only" type="button" title="Remove" aria-label="Remove">×</button>`;
      const signInAgain = li.querySelector('.mcp-sign-in-again');
      if (signInAgain) signInAgain.onclick = () => startMcpSignIn({ server_id: s.id }, signInAgain);
      li.querySelector('input[type="checkbox"]').onchange = e => {
        if (e.target.checked) enabledMcpServers.add(s.id); else enabledMcpServers.delete(s.id);
        noteToolSwitch(toolsSwitchedOnHere, s.id, e.target.checked);
        saveEnabledMcpServers();
      };
      li.querySelector('.endpoint-remove').onclick = async () => {
        if (!await confirmRemove(s.name)) return;
        await fetch('/api/mcp/servers/' + s.id, { method: 'DELETE' });
        enabledMcpServers.delete(s.id);
        saveEnabledMcpServers();
        await refreshMcpServerList();
      };
      settingsEls.mcpServerList.appendChild(li);
    }
  } catch (_) {
    settingsEls.mcpServerList.innerHTML = '<li class="settings-hint error">failed to load MCP servers</li>';
  }
}

async function addMcpPreset(preset, resultEl, path, env) {
  resultEl.textContent = 'starting…';
  resultEl.className = 'settings-hint';
  try {
    const r = await fetch('/api/mcp/servers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ preset, path: path || undefined, env: env || undefined }),
    });
    if (!r.ok) {
      const { detail } = await r.json().catch(() => ({}));
      throw new Error(detail || 'failed to start');
    }
    const server = await r.json();
    enabledMcpServers.add(server.id);
    saveEnabledMcpServers();
    resultEl.textContent = `added - ${server.tool_count} tool(s) available`;
    resultEl.className = 'settings-hint ok';
    await refreshMcpServerList();
  } catch (e) {
    resultEl.textContent = e.message;
    resultEl.className = 'settings-hint error';
  }
}

async function refreshMcpSignInServices() {
  try {
    const r = await fetch('/api/mcp/sign-in-services');
    const { services = [] } = await r.json();
    settingsEls.mcpServiceGrid.innerHTML = '';
    for (const service of services) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'mcp-service';
      const name = document.createElement('span');
      name.className = 'mcp-service-name';
      name.textContent = service.name;
      const host = document.createElement('span');
      host.className = 'mcp-service-host';
      host.textContent = service.host;
      button.append(name, host);
      button.onclick = () => startMcpSignIn({ service: service.id }, button);
      settingsEls.mcpServiceGrid.appendChild(button);
    }
  } catch (_) {
    settingsEls.mcpServiceGrid.innerHTML = '<p class="settings-hint error">failed to load the services</p>';
  }
}

async function startMcpSignIn(body, button) {
  const resultEl = settingsEls.mcpSignInResult;
  button.disabled = true;
  resultEl.textContent = 'Signing in: opening the sign-in page…';
  resultEl.className = 'settings-hint';
  try {
    const r = await fetch('/api/mcp/servers/sign-in', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const answer = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(answer.detail || 'could not start the sign-in');
    const notice = signInHostNotice(answer);
    if (notice && !await showDialog({ title: 'Sign in through another site?', text: notice, okLabel: 'Continue' })) {
      button.disabled = false;
      resultEl.textContent = 'Sign-in cancelled';
      return;
    }
    try { sessionStorage.setItem(MCP_SIGN_IN_MARKER, '1'); } catch (_) {}
    window.location.assign(answer.authorize_url);
  } catch (e) {
    button.disabled = false;
    resultEl.textContent = e.message;
    resultEl.className = 'settings-hint error';
    showToast(e.message, 'error');
  }
}

settingsEls.mcpSignInUrlBtn.onclick = () => {
  const url = settingsEls.mcpSignInUrl.value.trim();
  if (!url) return askFor(settingsEls.mcpSignInUrl, settingsEls.mcpSignInResult, 'Enter the address of the MCP server first.');
  startMcpSignIn({ url }, settingsEls.mcpSignInUrlBtn);
};

async function listedMcpServers() {
  try {
    const r = await fetch('/api/mcp/servers');
    const { servers = [] } = await r.json();
    return servers;
  } catch (_) {
    return [];
  }
}

function takeMcpSignInMarker() {
  try {
    const started = sessionStorage.getItem(MCP_SIGN_IN_MARKER) !== null;
    sessionStorage.removeItem(MCP_SIGN_IN_MARKER);
    return started;
  } catch (_) {
    return false;
  }
}

async function showMcpSignInResult() {
  const search = window.location.search;
  if (!signInResultFromSearch(search, true)) return;
  history.replaceState(null, '', window.location.pathname + searchWithoutSignInResult(search) + window.location.hash);
  const result = signInResultFromSearch(search, takeMcpSignInMarker());
  if (!result) return;
  const server = listedServer(result, await listedMcpServers());
  if (result.connected && server) {
    enabledMcpServers.add(server.id);
    saveEnabledMcpServers();
  }
  showToast(signInResultMessage(result, server ? server.name : ''), result.connected ? 'info' : 'error');
  openSettings('tools');
}
document.addEventListener('DOMContentLoaded', showMcpSignInResult);

settingsEls.addFilesystemBtn.onclick = () =>
  addMcpPreset('filesystem', settingsEls.mcpQuickAddResult, settingsEls.filesystemPath.value.trim());

let mcpRepository = [];

async function refreshMcpRepository() {
  try {
    const r = await fetch('/api/mcp/repository');
    const { repository = [] } = await r.json();
    mcpRepository = repository;
    settingsEls.mcpRepoSelect.innerHTML = '<option value="">Choose a server</option>';
    for (const entry of repository) {
      const opt = document.createElement('option');
      opt.value = entry.id;
      opt.textContent = entry.name;
      settingsEls.mcpRepoSelect.appendChild(opt);
    }
  } catch (_) {}
}

settingsEls.mcpRepoSelect.addEventListener('change', () => {
  const entry = mcpRepository.find(e => e.id === settingsEls.mcpRepoSelect.value);
  settingsEls.mcpRepoConfigureBox.hidden = !entry;
  settingsEls.mcpRepoResult.textContent = '';
  if (!entry) return;

  settingsEls.mcpRepoPathRow.hidden = !entry.needs_path;
  settingsEls.mcpRepoPath.value = '';
  settingsEls.mcpRepoPath.placeholder = 'path';

  settingsEls.mcpRepoEnvFields.innerHTML = '';
  for (const field of entry.env_fields) {
    const row = document.createElement('div');
    row.className = 'settings-row';
    const input = document.createElement('input');
    input.type = 'password';
    input.placeholder = field.label;
    input.dataset.envKey = field.key;
    input.autocomplete = 'off';
    row.appendChild(input);
    settingsEls.mcpRepoEnvFields.appendChild(row);
  }
});

settingsEls.mcpRepoAddBtn.onclick = () => {
  const entry = mcpRepository.find(e => e.id === settingsEls.mcpRepoSelect.value);
  if (!entry) return;
  const env = {};
  settingsEls.mcpRepoEnvFields.querySelectorAll('input').forEach(input => {
    env[input.dataset.envKey] = input.value;
  });
  addMcpPreset(entry.id, settingsEls.mcpRepoResult, settingsEls.mcpRepoPath.value.trim(), env).then(() => {
    settingsEls.mcpRepoSelect.value = '';
    settingsEls.mcpRepoConfigureBox.hidden = true;
  });
};

function setupDirBrowser({ browseBtn, box, pathLabel, list, selectBtn, targetInput }) {
  let current = '';

  async function load(path) {
    try {
      const url = '/api/browse-dir' + (path ? '?path=' + encodeURIComponent(path) : '');
      const r = await fetch(url);
      if (!r.ok) return;
      const data = await r.json();
      current = data.path;
      pathLabel.textContent = data.path;
      list.innerHTML = '';
      if (data.parent) {
        const up = document.createElement('li');
        up.className = 'endpoint-row';
        up.innerHTML = '<span class="endpoint-label">.. (up one level)</span>';
        up.onclick = () => load(data.parent);
        list.appendChild(up);
      }
      if (!data.entries.length && !data.parent) {
        list.innerHTML += '<li class="settings-hint">no subfolders here</li>';
      }
      for (const entry of data.entries) {
        const li = document.createElement('li');
        li.className = 'endpoint-row';
        li.innerHTML = `<span class="endpoint-label">📁 ${escapeHtml(entry.name)}</span>`;
        li.onclick = () => load(entry.path);
        list.appendChild(li);
      }
    } catch (_) {
      list.innerHTML = '<li class="settings-hint error">failed to browse</li>';
    }
  }

  browseBtn.onclick = () => {
    const wasHidden = box.hidden;
    box.hidden = !wasHidden;
    if (wasHidden) load(targetInput.value.trim());
  };
  selectBtn.onclick = () => {
    targetInput.value = current;
    box.hidden = true;
  };
}

setupDirBrowser({
  browseBtn: settingsEls.browseDirBtn, box: settingsEls.dirBrowserBox,
  pathLabel: settingsEls.dirBrowserPath, list: settingsEls.dirBrowserList,
  selectBtn: settingsEls.dirBrowserSelectBtn, targetInput: settingsEls.filesystemPath,
});

setupDirBrowser({
  browseBtn: settingsEls.comfyBrowseBtn, box: settingsEls.comfyDirBrowserBox,
  pathLabel: settingsEls.comfyDirBrowserPath, list: settingsEls.comfyDirBrowserList,
  selectBtn: settingsEls.comfyDirBrowserSelectBtn, targetInput: settingsEls.comfyCheckpointsDir,
});

function syncMcpTransportRows() {
  const remote = settingsEls.mcpTransport.value !== 'stdio';
  settingsEls.mcpCommandRow.hidden = remote;
  settingsEls.mcpArgsRow.hidden = remote;
  settingsEls.mcpUrlRow.hidden = !remote;
  settingsEls.mcpAuthRow.hidden = !remote;
}
settingsEls.mcpTransport.addEventListener('change', syncMcpTransportRows);
syncMcpTransportRows();

settingsEls.addMcpCustomBtn.onclick = async () => {
  const name = settingsEls.mcpName.value.trim();
  const transport = settingsEls.mcpTransport.value;
  const command = settingsEls.mcpCommand.value.trim();
  const args = settingsEls.mcpArgs.value.trim().split(/\s+/).filter(Boolean);
  const url = settingsEls.mcpUrl.value.trim();
  const auth = settingsEls.mcpAuthHeader.value.trim();
  if (transport === 'stdio' && !command) return askFor(settingsEls.mcpCommand, settingsEls.mcpCustomResult, 'Enter the command that starts the server first.');
  if (transport !== 'stdio' && !url) return askFor(settingsEls.mcpUrl, settingsEls.mcpCustomResult, 'Enter the address of the server first.');
  settingsEls.mcpCustomResult.textContent = transport === 'stdio' ? 'starting…' : 'connecting…';
  settingsEls.mcpCustomResult.className = 'settings-hint';
  try {
    const r = await fetch('/api/mcp/servers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        name: name || (transport === 'stdio' ? command : url), transport, command, args, url,
        headers: auth ? { Authorization: auth } : {},
      }),
    });
    if (!r.ok) {
      const { detail } = await r.json().catch(() => ({}));
      throw new Error(detail || 'failed to start');
    }
    const server = await r.json();
    enabledMcpServers.add(server.id);
    saveEnabledMcpServers();
    settingsEls.mcpCustomResult.textContent = `added - ${server.tool_count} tool(s) available`;
    settingsEls.mcpCustomResult.className = 'settings-hint ok';
    settingsEls.mcpName.value = '';
    settingsEls.mcpUrl.value = '';
    settingsEls.mcpAuthHeader.value = '';
    settingsEls.mcpCommand.value = '';
    settingsEls.mcpArgs.value = '';
    await refreshMcpServerList();
  } catch (e) {
    settingsEls.mcpCustomResult.textContent = e.message;
    settingsEls.mcpCustomResult.className = 'settings-hint error';
  }
};

settingsEls.toggleManageMemory.checked = enabledBuiltinTools.has('manage_memory');
settingsEls.toggleManageMemory.addEventListener('change', () => {
  if (settingsEls.toggleManageMemory.checked) enabledBuiltinTools.add('manage_memory');
  else enabledBuiltinTools.delete('manage_memory');
  saveEnabledBuiltinTools();
});

settingsEls.toggleSearchDocuments.checked = enabledBuiltinTools.has('search_documents');
settingsEls.toggleSearchDocuments.addEventListener('change', () => {
  if (settingsEls.toggleSearchDocuments.checked) enabledBuiltinTools.add('search_documents');
  else enabledBuiltinTools.delete('search_documents');
  saveEnabledBuiltinTools();
});

settingsEls.toggleManageTasks.checked = enabledBuiltinTools.has('manage_tasks');
settingsEls.toggleManageTasks.addEventListener('change', () => {
  if (settingsEls.toggleManageTasks.checked) enabledBuiltinTools.add('manage_tasks');
  else enabledBuiltinTools.delete('manage_tasks');
  saveEnabledBuiltinTools();
});

settingsEls.toggleManageEmail.checked = enabledBuiltinTools.has('manage_email');
settingsEls.toggleManageEmail.addEventListener('change', () => {
  if (settingsEls.toggleManageEmail.checked) enabledBuiltinTools.add('manage_email');
  else enabledBuiltinTools.delete('manage_email');
  saveEnabledBuiltinTools();
});

settingsEls.toggleManageNotes.checked = enabledBuiltinTools.has('manage_notes');
settingsEls.toggleManageNotes.addEventListener('change', () => {
  if (settingsEls.toggleManageNotes.checked) enabledBuiltinTools.add('manage_notes');
  else enabledBuiltinTools.delete('manage_notes');
  saveEnabledBuiltinTools();
});

settingsEls.toggleSearchWeb.checked = enabledBuiltinTools.has('search_web');
settingsEls.toggleSearchWeb.addEventListener('change', () => {
  if (settingsEls.toggleSearchWeb.checked) enabledBuiltinTools.add('search_web');
  else enabledBuiltinTools.delete('search_web');
  saveEnabledBuiltinTools();
});

settingsEls.toggleGithubCli.checked = enabledBuiltinTools.has('github_cli');
settingsEls.toggleGithubCli.addEventListener('change', () => {
  if (settingsEls.toggleGithubCli.checked) enabledBuiltinTools.add('github_cli');
  else enabledBuiltinTools.delete('github_cli');
  saveEnabledBuiltinTools();
});

settingsEls.toggleDeepResearch.checked = enabledBuiltinTools.has('deep_research');
settingsEls.toggleDeepResearch.addEventListener('change', () => {
  if (settingsEls.toggleDeepResearch.checked) enabledBuiltinTools.add('deep_research');
  else enabledBuiltinTools.delete('deep_research');
  saveEnabledBuiltinTools();
});

settingsEls.toggleGenerateImage.checked = enabledBuiltinTools.has('generate_image');
settingsEls.toggleGenerateImage.addEventListener('change', () => {
  if (settingsEls.toggleGenerateImage.checked) enabledBuiltinTools.add('generate_image');
  else enabledBuiltinTools.delete('generate_image');
  saveEnabledBuiltinTools();
});

settingsEls.toggleFindImage.checked = enabledBuiltinTools.has('find_image');
settingsEls.toggleFindImage.addEventListener('change', () => {
  if (settingsEls.toggleFindImage.checked) enabledBuiltinTools.add('find_image');
  else enabledBuiltinTools.delete('find_image');
  saveEnabledBuiltinTools();
});

settingsEls.toggleGenerateAudio.checked = enabledBuiltinTools.has('generate_audio');
settingsEls.toggleGenerateAudio.addEventListener('change', () => {
  if (settingsEls.toggleGenerateAudio.checked) enabledBuiltinTools.add('generate_audio');
  else enabledBuiltinTools.delete('generate_audio');
  saveEnabledBuiltinTools();
});

settingsEls.toggleGenerateVideo.checked = enabledBuiltinTools.has('generate_video');
settingsEls.toggleGenerateVideo.addEventListener('change', () => {
  if (settingsEls.toggleGenerateVideo.checked) enabledBuiltinTools.add('generate_video');
  else enabledBuiltinTools.delete('generate_video');
  saveEnabledBuiltinTools();
});

settingsEls.toggleGenerateDocument.checked = enabledBuiltinTools.has('generate_document');
settingsEls.toggleGenerateDocument.addEventListener('change', () => {
  if (settingsEls.toggleGenerateDocument.checked) enabledBuiltinTools.add('generate_document');
  else enabledBuiltinTools.delete('generate_document');
  saveEnabledBuiltinTools();
});

settingsEls.toggleAskUser.checked = enabledBuiltinTools.has('ask_user');
settingsEls.toggleAskUser.addEventListener('change', () => {
  if (settingsEls.toggleAskUser.checked) enabledBuiltinTools.add('ask_user');
  else enabledBuiltinTools.delete('ask_user');
  saveEnabledBuiltinTools();
});

settingsEls.toggleEditFile.checked = enabledBuiltinTools.has('edit_file');
settingsEls.editApprovalRow.hidden = !settingsEls.toggleEditFile.checked;
settingsEls.toggleEditFile.addEventListener('change', () => {
  if (settingsEls.toggleEditFile.checked) enabledBuiltinTools.add('edit_file');
  else enabledBuiltinTools.delete('edit_file');
  settingsEls.editApprovalRow.hidden = !settingsEls.toggleEditFile.checked;
  saveEnabledBuiltinTools();
});

settingsEls.toggleRunShell.checked = enabledBuiltinTools.has('run_shell');
settingsEls.shellApprovalRow.hidden = !settingsEls.toggleRunShell.checked;
settingsEls.toggleRunShell.addEventListener('change', () => {
  if (settingsEls.toggleRunShell.checked) enabledBuiltinTools.add('run_shell');
  else enabledBuiltinTools.delete('run_shell');
  settingsEls.shellApprovalRow.hidden = !settingsEls.toggleRunShell.checked;
  saveEnabledBuiltinTools();
});

const LEGACY_APPROVAL_KEYS = ['sf_edit_approval', 'sf_shell_approval'];
try { LEGACY_APPROVAL_KEYS.forEach(key => localStorage.removeItem(key)); } catch (_) {}

function showApprovalPolicy(policy) {
  settingsEls.toggleShellApproval.checked = policy.require_shell_approval !== false;
  settingsEls.toggleEditApproval.checked = policy.require_edit_approval !== false;
}

function showApprovalPolicyProblem(message) {
  settingsEls.approvalPolicyResult.hidden = !message;
  settingsEls.approvalPolicyResult.textContent = message;
}

async function loadApprovalPolicy() {
  showApprovalPolicy({});
  try {
    const r = await fetch('/api/approval-policy');
    if (!r.ok) throw new Error('server error ' + r.status);
    showApprovalPolicy(await r.json());
    showApprovalPolicyProblem('');
  } catch (e) {
    showApprovalPolicyProblem('could not load the approval settings, so both stay on: ' + e.message);
  }
}

async function saveApprovalPolicy(change, toggle) {
  try {
    const r = await fetch('/api/approval-policy', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(change),
    });
    const answer = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(answer.detail || 'server error ' + r.status);
    showApprovalPolicy(answer);
    showApprovalPolicyProblem('');
  } catch (e) {
    toggle.checked = !toggle.checked;
    showApprovalPolicyProblem('not saved: ' + e.message);
  }
}

settingsEls.toggleShellApproval.addEventListener('change', () => {
  saveApprovalPolicy({ require_shell_approval: settingsEls.toggleShellApproval.checked }, settingsEls.toggleShellApproval);
});
settingsEls.toggleEditApproval.addEventListener('change', () => {
  saveApprovalPolicy({ require_edit_approval: settingsEls.toggleEditApproval.checked }, settingsEls.toggleEditApproval);
});
loadApprovalPolicy();

function showToolSelection(settings) {
  settingsEls.toggleOnlyNeededTools.checked = settings.account !== false;
  settingsEls.toggleOnlyNeededToolsServer.checked = settings.server !== false;
  settingsEls.toggleOnlyNeededTools.disabled = settings.server === false;
}

function showToolSelectionProblem(message) {
  settingsEls.toolSelectionResult.hidden = !message;
  settingsEls.toolSelectionResult.textContent = message;
}

async function loadToolSelection() {
  showToolSelection({});
  try {
    const r = await fetch('/api/tool-selection');
    if (!r.ok) throw new Error('server error ' + r.status);
    showToolSelection(await r.json());
    showToolSelectionProblem('');
  } catch (e) {
    showToolSelectionProblem('could not load this setting: ' + e.message);
  }
}

async function saveToolSelection(change, toggle) {
  try {
    const r = await fetch('/api/tool-selection', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(change),
    });
    const answer = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(answer.detail || 'server error ' + r.status);
    showToolSelection(answer);
    showToolSelectionProblem('');
  } catch (e) {
    toggle.checked = !toggle.checked;
    showToolSelectionProblem('not saved: ' + e.message);
  }
}

settingsEls.toggleOnlyNeededTools.addEventListener('change', () => {
  saveToolSelection({ account: settingsEls.toggleOnlyNeededTools.checked }, settingsEls.toggleOnlyNeededTools);
});
settingsEls.toggleOnlyNeededToolsServer.addEventListener('change', () => {
  saveToolSelection({ server: settingsEls.toggleOnlyNeededToolsServer.checked }, settingsEls.toggleOnlyNeededToolsServer);
});
loadToolSelection();
