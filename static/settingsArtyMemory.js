'use strict';

const ARTY_FACT_MAX_CHARS = 300;
const ARTY_RECENT_PAGE = 20;
const ARTY_MILLISECONDS_PER_SECOND = 1000;
let artyMemoryEntities = [];
let artyRecentFacts = [];
let artyRecentNextOffset = null;

function artyMemoryElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function artyMemoryButton(className, text, label) {
  const button = artyMemoryElement('button', className, text);
  button.type = 'button';
  if (label) {
    button.title = label;
    button.setAttribute('aria-label', label);
  }
  return button;
}

function showArtyMemoryNote(target, text, isError) {
  target.textContent = text;
  target.className = 'settings-hint' + (isError ? ' error' : '');
}

async function askArtyMemory(action, body) {
  const r = await fetch('/api/arty-memory/' + action, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error(await failureMessage(r, artyActionFailure(action, r.status)));
  return r.json();
}

async function changeArtyMemory(action, body, noteTarget, doneText) {
  try {
    await askArtyMemory(action, body);
  } catch (e) {
    showArtyMemoryNote(noteTarget, e.message, true);
    return false;
  }
  await Promise.all([refreshArtyMemory(), refreshArtyRecent()]);
  showArtyMemoryNote(noteTarget, doneText, false);
  return true;
}

async function refreshArtyMemory() {
  try {
    const r = await fetch('/api/arty-memory');
    if (!r.ok) throw new Error(await failureMessage(r, `could not load Arty's memory (error ${r.status})`));
    const { entities = [] } = await r.json();
    artyMemoryEntities = entities;
  } catch (e) {
    artyMemoryEntities = [];
    settingsEls.artyMemoryList.replaceChildren();
    showArtyMemoryNote(settingsEls.artyMemoryStatus, e.message, true);
    return;
  }
  showArtyMemoryNote(settingsEls.artyMemoryStatus, '', false);
  renderArtyMemory();
}

function artyEntityRow(row) {
  const li = artyMemoryElement('li', 'endpoint-row arty-memory-entity');
  const remove = artyMemoryButton('endpoint-remove', '×', `Remove ${row.name} and everything saved about it`);
  remove.onclick = async () => {
    if (!await confirmRemove(`${row.name} and everything Arty saved about it`)) return;
    await changeArtyMemory('delete', { entity: row.name }, settingsEls.artyMemoryStatus, `Removed ${row.name}.`);
  };
  li.append(artyMemoryElement('strong', 'endpoint-label', row.name), artyMemoryElement('span', 'endpoint-meta', row.type),
    remove);
  return li;
}

function startArtyFactEdit(li, entity, fact) {
  const input = artyMemoryElement('input');
  input.type = 'text';
  input.value = fact;
  input.maxLength = ARTY_FACT_MAX_CHARS;
  input.setAttribute('aria-label', `New wording for this fact about ${entity}`);
  const save = artyMemoryButton('btn send', 'Save');
  const cancel = artyMemoryButton('btn ghost', 'Cancel');
  save.onclick = async () => {
    const wording = input.value.trim();
    if (!wording) return;
    save.disabled = true;
    const saved = await changeArtyMemory('edit', { entity, old: fact, new: wording }, settingsEls.artyMemoryStatus,
      'Saved.');
    if (!saved) save.disabled = false;
  };
  cancel.onclick = renderArtyMemory;
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter') save.onclick();
    if (e.key === 'Escape') renderArtyMemory();
  });
  li.replaceChildren(input, save, cancel);
  input.focus();
}

function artyFactRow(entity, fact) {
  const li = artyMemoryElement('li', 'endpoint-row arty-memory-fact');
  const edit = artyMemoryButton('btn ghost', 'Edit', `Edit this fact about ${entity}`);
  const remove = artyMemoryButton('endpoint-remove', '×', `Remove this fact about ${entity}`);
  edit.onclick = () => startArtyFactEdit(li, entity, fact);
  remove.onclick = async () => {
    if (!await confirmRemove(`this fact about ${entity}`)) return;
    await changeArtyMemory('delete', { entity, fact }, settingsEls.artyMemoryStatus, 'Removed.');
  };
  li.append(artyMemoryElement('span', 'endpoint-label', fact), edit, remove);
  return li;
}

function renderArtyMemory() {
  const rows = artyMemoryRows(artyMemoryEntities, settingsEls.artyMemorySearch.value);
  const list = settingsEls.artyMemoryList;
  list.replaceChildren();
  if (!rows.length) {
    const empty = artyMemoryEntities.length ? 'nothing matches that search' : 'Arty has nothing saved yet';
    list.append(artyMemoryElement('li', 'settings-hint', empty));
    return;
  }
  for (const row of rows) list.append(artyEntityRow(row), ...row.facts.map(fact => artyFactRow(row.name, fact)));
}

settingsEls.artyMemorySearch.addEventListener('input', renderArtyMemory);
settingsEls.refreshArtyMemoryBtn.onclick = refreshArtyMemory;
settingsEls.addArtyMemoryBtn.onclick = async () => {
  const entity = settingsEls.artyMemoryEntity.value.trim();
  const fact = settingsEls.artyMemoryFact.value.trim();
  if (!entity || !fact) {
    showArtyMemoryNote(settingsEls.artyMemoryAddResult, 'Fill in who or what it is about and the fact.', true);
    return;
  }
  const body = { entity, fact };
  const type = settingsEls.artyMemoryType.value.trim();
  if (type) body.type = type;
  if (await changeArtyMemory('add', body, settingsEls.artyMemoryAddResult, `Added to ${entity}.`)) {
    settingsEls.artyMemoryFact.value = '';
  }
};

function artyRecentRow(item) {
  const li = artyMemoryElement('li', 'endpoint-row arty-memory-fact');
  const remove = artyMemoryButton('endpoint-remove', '×', `Remove this fact about ${item.entity}`);
  remove.onclick = async () => {
    if (!await confirmRemove(`this fact about ${item.entity}`)) return;
    await changeArtyMemory('delete', { entity: item.entity, fact: item.fact }, settingsEls.artyForgetResult, 'Removed.');
  };
  const nowSeconds = Date.now() / ARTY_MILLISECONDS_PER_SECOND;
  li.append(artyMemoryElement('span', 'endpoint-label', item.fact),
    artyMemoryElement('span', 'endpoint-meta', `${item.entity} · ${artyLearnedLine(item, nowSeconds)}`), remove);
  return li;
}

function renderArtyRecent() {
  const list = settingsEls.artyRecentList;
  list.replaceChildren();
  if (!artyRecentFacts.length) list.append(artyMemoryElement('li', 'settings-hint', 'Arty has not noted when it learned anything yet'));
  for (const item of artyRecentFacts) list.append(artyRecentRow(item));
  settingsEls.artyRecentMoreBtn.hidden = artyRecentNextOffset === null;
}

async function loadArtyRecent(offset) {
  const r = await fetch(`/api/arty-memory/recent?offset=${offset}&limit=${ARTY_RECENT_PAGE}`);
  if (!r.ok) throw new Error(await failureMessage(r, `could not load what Arty learned lately (error ${r.status})`));
  const { facts = [], next_offset: nextOffset = null } = await r.json();
  const learned = facts.filter(item => item.fact && Number.isFinite(item.learned));
  const reachedUntimed = learned.length < facts.length;
  return { learned, nextOffset: reachedUntimed ? null : nextOffset };
}

async function refreshArtyRecent() {
  try {
    const page = await loadArtyRecent(0);
    artyRecentFacts = page.learned;
    artyRecentNextOffset = page.nextOffset;
  } catch (e) {
    artyRecentFacts = [];
    artyRecentNextOffset = null;
    settingsEls.artyRecentList.replaceChildren();
    settingsEls.artyRecentMoreBtn.hidden = true;
    showArtyMemoryNote(settingsEls.artyForgetResult, e.message, true);
    return;
  }
  renderArtyRecent();
}

settingsEls.artyRecentMoreBtn.onclick = async () => {
  try {
    const page = await loadArtyRecent(artyRecentNextOffset);
    artyRecentFacts = artyRecentFacts.concat(page.learned);
    artyRecentNextOffset = page.nextOffset;
  } catch (e) {
    showArtyMemoryNote(settingsEls.artyForgetResult, e.message, true);
    return;
  }
  renderArtyRecent();
};

settingsEls.artyForgetBtn.onclick = async () => {
  const minutes = artyForgetMinutes(settingsEls.artyForgetMinutes.value);
  if (minutes === null) {
    showArtyMemoryNote(settingsEls.artyForgetResult, 'Type a whole number of minutes from 1 to 1440.', true);
    return;
  }
  if (!await confirmRemove(`everything Arty learned in the last ${minutes} minutes`)) return;
  settingsEls.artyForgetBtn.disabled = true;
  try {
    const answer = await askArtyMemory('forget-recent', { minutes });
    showArtyMemoryNote(settingsEls.artyForgetResult, artyForgetSummary(answer, minutes), false);
  } catch (e) {
    showArtyMemoryNote(settingsEls.artyForgetResult, e.message, true);
  } finally {
    settingsEls.artyForgetBtn.disabled = false;
  }
  await Promise.all([refreshArtyMemory(), refreshArtyRecent()]);
};
