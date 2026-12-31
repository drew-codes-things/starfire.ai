'use strict';

const modelCheckEls = {
  list: $('modelCheckList'), result: $('modelCheckResult'), refresh: $('refreshModelChecksBtn'),
  other: $('modelCheckOther'), checkOther: $('checkOtherModelBtn'),
  waiting: $('modelChecksWaiting'), waitingButtons: $('modelChecksWaitingButtons'),
};
const LEVEL_WORDS = {
  none: 'chat only', careful: 'careful: only looks things up, changes wait for approval',
  basic: 'the smaller set of tools, also after a good check (3 to 12 billion parameters)', full: 'all tools',
};
const STATE_WORDS = {
  running: 'check running', waiting: 'check waits for a quiet moment', needs_the_button: 'check waits for your button',
};
const NEEDS_THE_BUTTON = 'needs_the_button';
const FEWEST_TOKENS_FOR_A_CHECK = 8000;
const MOST_TOKENS_FOR_A_CHECK = 15000;
let modelsWithoutACheck = [];

function modelCheckElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function showModelCheckNote(text, kind) {
  modelCheckEls.result.textContent = text;
  modelCheckEls.result.className = 'settings-hint' + (kind ? ' ' + kind : '');
}

function hasFullToolsUnchecked(entry) {
  return entry.tool_tier === 'full' && !entry.result && !entry.state && !entry.problem;
}

function modelCheckSummary(entry) {
  const parts = [entry.connection, LEVEL_WORDS[entry.tool_tier] || entry.tool_tier];
  if (entry.state) parts.push(STATE_WORDS[entry.state] || entry.state);
  if (entry.result && entry.result.was_given_up) {
    parts.push('the check was given up after several tries and starts again only by the button');
  } else if (entry.result) {
    parts.push(`checked ${new Date(entry.result.finished * 1000).toLocaleString()}`);
    parts.push(...entry.result.areas.map(area => `${area.name} ${area.right} of ${area.asked}`));
  } else if (!entry.state) {
    parts.push('not checked');
  }
  if (entry.problem) parts.push(`the last check was given up: ${entry.problem}`);
  if (entry.not_checked_because) parts.push(entry.not_checked_because);
  return parts.filter(Boolean).join(' · ');
}

async function startModelCheck(entry) {
  try {
    await accountRequest('POST', '/api/model-checks', { endpoint_id: entry.endpoint_id, model: entry.model });
    showModelCheckNote(`${entry.model} is checked when it is loaded and nobody is chatting`, 'ok');
    await refreshModelChecks();
  } catch (e) {
    showModelCheckNote(e.message, 'error');
  }
}

function modelCheckRow(entry) {
  const row = modelCheckElement('li', 'endpoint-row');
  const label = modelCheckElement('span', 'endpoint-label', `${entry.model} `);
  label.append(modelCheckElement('span', 'endpoint-meta', modelCheckSummary(entry)));
  row.append(label);
  if (entry.not_checked_because) return row;
  const button = modelCheckElement('button', 'btn ghost', entry.result ? 'check again' : 'check');
  button.type = 'button';
  button.setAttribute('aria-label', `Check ${entry.model} on ${entry.connection}`);
  button.onclick = () => startModelCheck(entry);
  row.append(button);
  return row;
}

function aboutTokens(models) {
  const [fewest, most] = [FEWEST_TOKENS_FOR_A_CHECK, MOST_TOKENS_FOR_A_CHECK].map(each => (each * models).toLocaleString('en'));
  return `about ${fewest} to ${most} tokens`;
}

async function startWaitingChecks(connection) {
  try {
    await accountRequest('POST', '/api/model-checks', { endpoint_id: connection.id });
    showModelCheckNote(`the models of ${connection.name} are checked when nobody is chatting`, 'ok');
    await refreshModelChecks();
  } catch (e) {
    showModelCheckNote(e.message, 'error');
  }
}

function waitingConnections(entries) {
  const connections = new Map();
  for (const entry of entries.filter(each => each.state === NEEDS_THE_BUTTON)) {
    const known = connections.get(entry.endpoint_id) || { id: entry.endpoint_id, name: entry.connection, models: 0 };
    connections.set(entry.endpoint_id, { ...known, models: known.models + 1 });
  }
  return [...connections.values()];
}

function waitingButton(connection) {
  const button = modelCheckElement('button', 'btn ghost',
    `Check ${connection.models} on ${connection.name} (can cost a little money, ${aboutTokens(connection.models)})`);
  button.type = 'button';
  button.onclick = () => startWaitingChecks(connection);
  return button;
}

function showWaitingChecks(entries) {
  const connections = waitingConnections(entries);
  const count = connections.reduce((sum, connection) => sum + connection.models, 0);
  modelCheckEls.waiting.hidden = !count;
  modelCheckEls.waiting.textContent = `${count} ${count === 1 ? 'model waits' : 'models wait'} for you to start the check`;
  modelCheckEls.waitingButtons.replaceChildren(...connections.map(waitingButton));
}

function otherModelChoice(entry, index) {
  const choice = modelCheckElement('option', '', `${entry.model} (${entry.connection})`);
  choice.value = String(index);
  return choice;
}

async function refreshModelChecks() {
  if (!holdsAny(currentUser, 'connections.manage')) return;
  try {
    const { models } = await accountRequest('GET', '/api/model-checks');
    const shown = models.filter(entry => !hasFullToolsUnchecked(entry));
    modelsWithoutACheck = models.filter(entry => hasFullToolsUnchecked(entry) && !entry.not_checked_because);
    showWaitingChecks(models);
    modelCheckEls.list.replaceChildren(...shown.map(modelCheckRow));
    if (!shown.length) modelCheckEls.list.append(modelCheckElement('li', 'settings-hint', 'no model needs a check'));
    modelCheckEls.other.replaceChildren(...modelsWithoutACheck.map(otherModelChoice));
    modelCheckEls.checkOther.disabled = !modelsWithoutACheck.length;
  } catch (e) {
    modelCheckEls.list.replaceChildren(modelCheckElement('li', 'settings-hint error', e.message));
  }
}

modelCheckEls.refresh.onclick = refreshModelChecks;
modelCheckEls.checkOther.onclick = async () => {
  const entry = modelsWithoutACheck[Number(modelCheckEls.other.value)];
  if (entry) await startModelCheck(entry);
};
