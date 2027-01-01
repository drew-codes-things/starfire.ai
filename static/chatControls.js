'use strict';

const CHAT_PARAMS = [
  { key: 'temperature', label: 'temperature', step: '0.05', min: '0', max: '2' },
  { key: 'top_p', label: 'top p', step: '0.05', min: '0', max: '1' },
  { key: 'top_k', label: 'top k', step: '1', min: '0' },
  { key: 'num_predict', label: 'max tokens', step: '1', min: '1' },
  { key: 'num_ctx', label: 'context length', step: '256', min: '256' },
  { key: 'repeat_penalty', label: 'repeat penalty', step: '0.05', min: '0' },
  { key: 'seed', label: 'seed', step: '1', min: '0' },
];

let chatParams = {};
try { chatParams = JSON.parse(localStorage.getItem('sf_params') || '{}') || {}; } catch (_) {}

function defaultChatControls() {
  let systemPrompt = '';
  let params = {};
  try {
    systemPrompt = localStorage.getItem('sf_sys') || '';
    params = JSON.parse(localStorage.getItem('sf_params') || '{}') || {};
  } catch (_) {}
  return { system_prompt: systemPrompt, params };
}

function saveDefaultChatControls(controls) {
  try {
    localStorage.setItem('sf_sys', controls.system_prompt);
    localStorage.setItem('sf_params', JSON.stringify(controls.params));
  } catch (_) {}
}

function currentChatControls() {
  return { system_prompt: els.sysPrompt.value, params: { ...chatParams } };
}

function chatHasOwnControls() {
  return !!currentSessionId && !isTemporaryChat();
}

function updateControlsScope() {
  const own = chatHasOwnControls();
  $('controlsScope').textContent = own
    ? 'Saved with this chat only. New chats start from your defaults.'
    : 'These are your defaults. Each chat keeps its own copy once it is saved.';
  $('controlsUseDefaultsBtn').hidden = !own;
  $('controlsSaveDefaultBtn').hidden = !own;
}

function showChatControls(controls) {
  els.sysPrompt.value = controls.system_prompt;
  chatParams = { ...controls.params };
  renderParamGrid();
  updateControlsScope();
}

function showSessionControls(session) {
  noteChatProject(session.project_id);
  showChatControls(resolveChatControls(session, defaultChatControls()));
}

let controlsSaveTimer = null;

function onChatControlsEdited() {
  if (!chatHasOwnControls()) {
    saveDefaultChatControls(currentChatControls());
    return;
  }
  const sessionId = currentSessionId;
  const controls = currentChatControls();
  clearTimeout(controlsSaveTimer);
  controlsSaveTimer = setTimeout(() => {
    apiJson('/api/chat/sessions/' + sessionId, { method: 'PUT', body: controls })
      .catch(e => showToast(`Could not save the chat controls: ${e.message}`, 'error'));
  }, CONTROLS_SAVE_DEBOUNCE_MS);
}

function renderParamGrid() {
  const grid = $('paramGrid');
  grid.innerHTML = '';
  for (const param of CHAT_PARAMS) {
    const id = 'param_' + param.key;
    const label = document.createElement('label');
    label.htmlFor = id;
    label.textContent = param.label;
    const input = document.createElement('input');
    const field = paramFieldState(param.key, chatParams, currentModel());
    Object.assign(input, { id, type: 'number', step: param.step, placeholder: 'default', disabled: field.disabled });
    if (param.min) input.min = param.min;
    if (param.max) input.max = param.max;
    input.value = field.value;
    input.addEventListener('input', () => {
      const value = input.value === '' ? null : Number(input.value);
      if (value === null || Number.isNaN(value)) delete chatParams[param.key];
      else chatParams[param.key] = value;
      onChatControlsEdited();
    });
    grid.append(label, input);
    if (field.note) grid.append(paramNote(id, input, field.note));
  }
}

function paramNote(id, input, text) {
  const note = document.createElement('p');
  Object.assign(note, { id: id + '_note', className: 'settings-hint param-note', textContent: text });
  input.setAttribute('aria-describedby', note.id);
  return note;
}

function chatOptions() {
  return chatOptionsFor(chatParams, CHAT_PARAMS.map(param => param.key), currentModel());
}

function toggleControls(force) {
  const panel = $('controlsPanel');
  const hadFocus = panel.contains(document.activeElement);
  panel.hidden = typeof force === 'boolean' ? !force : !panel.hidden;
  if (!panel.hidden) refreshContextView();
  $('controlsBtn').classList.toggle('active', !panel.hidden);
  $('controlsScrim').hidden = panel.hidden || !isNarrowScreen();
  if (panel.hidden && hadFocus) $('controlsBtn').focus();
}

$('controlsBtn').onclick = () => toggleControls();
$('controlsScrim').onclick = () => toggleControls(false);
$('controlsCloseBtn').onclick = () => toggleControls(false);
$('resetParamsBtn').onclick = () => { chatParams = {}; renderParamGrid(); onChatControlsEdited(); };
$('controlsUseDefaultsBtn').onclick = () => { showChatControls(defaultChatControls()); onChatControlsEdited(); };
$('controlsSaveDefaultBtn').onclick = () => {
  saveDefaultChatControls(currentChatControls());
  showToast('Saved as your defaults for new chats');
};
els.modelList.addEventListener('change', renderParamGrid);
renderParamGrid();
updateControlsScope();

function exportMenuItems() {
  return [...$('exportMenu').querySelectorAll('button:not([hidden])')];
}

$('exportBtn').onclick = e => {
  e.stopPropagation();
  const menu = $('exportMenu');
  const opening = menu.hidden;
  closeAllMenus();
  menu.hidden = !opening;
  placeMenu(menu);
  if (opening) exportMenuItems()[0].focus();
};
$('exportMenu').addEventListener('keydown', menuKeyHandler(exportMenuItems, closeMenusAndReturnFocus));
$('exportMenu').querySelectorAll('[data-format]').forEach(btn => {
  btn.onclick = () => { $('exportMenu').hidden = true; exportChat(btn.dataset.format); };
});

const CONTEXT_REFRESH_DELAY_MS = 700;
const NO_CONTEXT_YET = 'Open a saved chat to see how full its context is.';
let contextRefreshTimer = null;
let contextRequestNumber = 0;

function currentContextRequestBody() {
  const model = currentModel();
  return contextRequestBody(model, chatOptions(), els.sysPrompt.value, enabledMcpServers, enabledBuiltinTools,
    !!model && modelHasOwnTools(model), !!model && isAutoChoice(model));
}

function paintContextView(view) {
  const shown = contextView(view);
  const meter = $('contextMeter');
  $('contextHeadline').textContent = shown.headline;
  meter.hidden = shown.percent === null;
  meter.className = 'context-meter ' + shown.state;
  meter.setAttribute('aria-valuenow', String(shown.percent));
  meter.setAttribute('aria-valuetext', shown.headline);
  $('contextMeterUsed').style.width = shown.percent + '%';
  $('contextRows').replaceChildren(...shown.rows.map(row => {
    const item = document.createElement('li');
    const name = document.createElement('span');
    const amount = document.createElement('span');
    name.textContent = row.label;
    amount.textContent = row.text;
    item.append(name, amount);
    return item;
  }));
  $('contextNotes').replaceChildren(...shown.notes.map(note => {
    const item = document.createElement('li');
    item.textContent = note;
    return item;
  }));
  $('compactBtn').disabled = !shown.canCompact || busy;
  $('compactBtn').classList.toggle('ghost', !shown.suggestCompact);
  $('undoCompactBtn').hidden = !shown.canUndo;
}

function paintNoContextView(text) {
  $('contextHeadline').textContent = text;
  $('contextMeter').hidden = true;
  $('contextRows').replaceChildren();
  $('contextNotes').replaceChildren();
  $('compactBtn').disabled = true;
  $('undoCompactBtn').hidden = true;
}

async function refreshContextView() {
  if ($('controlsPanel').hidden) return;
  if (!currentSessionId || isTemporaryChat()) {
    paintNoContextView(NO_CONTEXT_YET);
    return;
  }
  const requestNumber = ++contextRequestNumber;
  const sessionId = currentSessionId;
  try {
    const view = await apiJson(`/api/chat/sessions/${sessionId}/context`, { method: 'POST', body: currentContextRequestBody() });
    if (requestNumber === contextRequestNumber && sessionId === currentSessionId) paintContextView(view);
  } catch (e) {
    if (requestNumber === contextRequestNumber) paintNoContextView(`Could not read the context: ${e.message}`);
  }
}

function scheduleContextRefresh() {
  if ($('controlsPanel').hidden) return;
  clearTimeout(contextRefreshTimer);
  contextRefreshTimer = setTimeout(refreshContextView, CONTEXT_REFRESH_DELAY_MS);
}

async function changeCompaction(button, path, doneText, mergeResult) {
  if (busy || !currentSessionId) return;
  const sessionId = currentSessionId;
  const view = $('contextView');
  busy = true;
  view.setAttribute('aria-busy', 'true');
  button.disabled = true;
  try {
    const model = currentModel();
    const picked = model && !isAutoChoice(model) ? { endpoint_id: model.endpoint_id, model: model.id } : {};
    const result = await apiJson(`/api/chat/sessions/${sessionId}/${path}`, { method: 'POST', body: picked });
    if (sessionId !== currentSessionId) return;
    messages = mergeResult(messages, result);
    rerenderAll();
    showToast(doneText);
  } catch (e) {
    if (e.original) printFailure(e.message, e.original);
    else showToast(e.message, 'error');
  } finally {
    busy = false;
    view.setAttribute('aria-busy', 'false');
    await refreshContextView();
    const next = [button, $('compactBtn'), $('controlsCloseBtn')].find(candidate => !candidate.hidden && !candidate.disabled);
    next.focus();
  }
}

$('compactBtn').onclick = () => changeCompaction($('compactBtn'), 'compact', 'Older messages were summarised. Undo compact brings them back.',
  (local, result) => messagesAfterCompact(local, result.summarised, result.messages[0]));
$('undoCompactBtn').onclick = () => changeCompaction($('undoCompactBtn'), 'compact/undo', 'The original messages are back.',
  (local, result) => messagesAfterUndo(local, result.messages.slice(0, result.restored)));
els.modelList.addEventListener('change', scheduleContextRefresh);
els.sysPrompt.addEventListener('input', scheduleContextRefresh);
