'use strict';

const webhookEls = {
  form: $('webhookForm'), heading: $('webhookFormHeading'), name: $('webhookName'), url: $('webhookUrl'),
  events: $('webhookEvents'), privateText: $('webhookPrivateText'), privateAddress: $('webhookPrivateAddress'),
  submit: $('saveWebhookBtn'), cancel: $('cancelWebhookBtn'), result: $('webhookResult'),
  shown: $('webhookSecretShown'), secret: $('webhookSecret'), copy: $('copyWebhookSecretBtn'), list: $('webhookList'),
};
let webhookEventsOffered = [];
let editedWebhookId = null;

function webhookElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function showWebhookNote(text, kind) {
  webhookEls.result.textContent = text;
  webhookEls.result.className = 'settings-hint' + (kind ? ' ' + kind : '');
}

function webhookEventLabel(name) {
  const offered = webhookEventsOffered.find(event => event.name === name);
  return offered ? offered.label : name;
}

function webhookSummary(webhook) {
  const parts = [webhook.url || 'the address cannot be read', webhook.events.map(webhookEventLabel).join(', ')];
  if (webhook.include_private_text) parts.push('sends private text');
  if (webhook.allow_private_address) parts.push('may use a private address');
  if (!webhook.enabled) parts.push('off');
  return parts.join(' · ');
}

function deliverySummary(delivery) {
  const parts = [new Date(delivery.created).toLocaleString(), webhookEventLabel(delivery.event), delivery.state];
  if (delivery.attempts) parts.push(`${delivery.attempts} ${delivery.attempts === 1 ? 'try' : 'tries'}`);
  if (delivery.status && !delivery.problem) parts.push(`answered ${delivery.status}`);
  if (delivery.problem) parts.push(delivery.problem);
  if (delivery.next_try) parts.push(`next try ${new Date(delivery.next_try).toLocaleTimeString()}`);
  return parts.join(' · ');
}

function webhookEventChoice(event, ticked) {
  const label = webhookElement('label', 'theme-toggle');
  const box = webhookElement('input');
  box.type = 'checkbox';
  box.value = event.name;
  box.checked = ticked;
  label.append(box, webhookElement('span', '', event.label));
  const row = webhookElement('div', 'settings-row');
  row.append(label);
  return row;
}

function editWebhook(webhook) {
  editedWebhookId = webhook ? webhook.id : null;
  webhookEls.heading.textContent = webhook ? `Change ${webhook.name}` : 'Add a webhook';
  webhookEls.name.value = webhook ? webhook.name : '';
  webhookEls.url.value = webhook ? webhook.url : '';
  webhookEls.privateText.checked = !!webhook && webhook.include_private_text;
  webhookEls.privateAddress.checked = !!webhook && webhook.allow_private_address;
  webhookEls.submit.textContent = webhook ? 'Save webhook' : 'Add webhook';
  webhookEls.cancel.hidden = !webhook;
  const ticked = webhook ? webhook.events : [];
  webhookEls.events.replaceChildren(...webhookEventsOffered.map(event => webhookEventChoice(event, ticked.includes(event.name))));
}

function showWebhookSecret(secret) {
  webhookEls.secret.value = secret;
  webhookEls.shown.hidden = !secret;
}

function webhookBody() {
  return {
    name: webhookEls.name.value.trim(), url: webhookEls.url.value.trim(),
    events: [...webhookEls.events.querySelectorAll('input:checked')].map(box => box.value),
    include_private_text: webhookEls.privateText.checked, allow_private_address: webhookEls.privateAddress.checked,
  };
}

function webhookPath(webhook, action = '') {
  return `/api/webhooks/${encodeURIComponent(webhook.id)}${action}`;
}

async function runWebhookAction(action) {
  try {
    await action();
  } catch (e) {
    showWebhookNote(e.message, 'error');
  }
}

async function testWebhook(webhook) {
  showWebhookNote(`sending a test to ${webhook.name}…`);
  const delivery = await accountRequest('POST', webhookPath(webhook, '/test'));
  const delivered = delivery.state === 'delivered';
  showWebhookNote(delivered ? `${webhook.name} answered ${delivery.status}` : `the test did not arrive: ${delivery.problem}`,
    delivered ? 'ok' : 'error');
}

async function toggleWebhookLog(webhook, row, button) {
  const open = row.querySelector('ul');
  if (open) {
    open.remove();
    button.setAttribute('aria-expanded', 'false');
    return;
  }
  const { deliveries } = await accountRequest('GET', webhookPath(webhook, '/deliveries'));
  const log = webhookElement('ul', 'webhook-log');
  log.append(...deliveries.map(delivery => webhookElement('li', 'endpoint-meta', deliverySummary(delivery))));
  if (!deliveries.length) log.append(webhookElement('li', 'endpoint-meta', 'nothing sent yet'));
  row.append(log);
  button.setAttribute('aria-expanded', 'true');
}

async function switchWebhook(webhook) {
  await accountRequest('PATCH', webhookPath(webhook), { enabled: !webhook.enabled });
  showWebhookNote(`${webhook.name} is ${webhook.enabled ? 'off' : 'on'}`, 'ok');
  await refreshWebhooks();
}

async function renewSigningSecret(webhook) {
  const agreed = await showDialog({
    title: `Make a new secret for ${webhook.name}?`, okLabel: 'make a new secret', danger: true,
    text: 'The old secret stops at once, so the other side has to get the new one.',
  });
  if (!agreed) return;
  const { secret } = await accountRequest('POST', webhookPath(webhook, '/secret'));
  showWebhookSecret(secret);
  showWebhookNote(`copy the new secret of ${webhook.name} now, starfire does not show it again`, 'ok');
}

async function deleteWebhook(webhook) {
  if (!await confirmRemove(`the webhook ${webhook.name}`)) return;
  await accountRequest('DELETE', webhookPath(webhook));
  showWebhookNote(`deleted ${webhook.name}`, 'ok');
  if (editedWebhookId === webhook.id) editWebhook(null);
  webhookEls.name.focus();
  await refreshWebhooks();
}

function webhookButton(webhook, text, what, action) {
  const button = webhookElement('button', 'btn ghost', text);
  button.type = 'button';
  button.setAttribute('aria-label', `${what} ${webhook.name}`);
  button.onclick = () => runWebhookAction(() => action(button));
  return button;
}

function webhookRow(webhook) {
  const row = webhookElement('li', 'endpoint-row');
  const label = webhookElement('span', 'endpoint-label', `${webhook.name} `);
  label.append(webhookElement('span', 'endpoint-meta', webhookSummary(webhook)));
  const log = webhookButton(webhook, 'log', 'Show the deliveries of', button => toggleWebhookLog(webhook, row, button));
  log.setAttribute('aria-expanded', 'false');
  row.append(label,
    webhookButton(webhook, 'test', 'Send a test to', () => testWebhook(webhook)), log,
    webhookButton(webhook, 'change', 'Change', async () => { editWebhook(webhook); webhookEls.name.focus(); }),
    webhookButton(webhook, webhook.enabled ? 'turn off' : 'turn on', webhook.enabled ? 'Turn off' : 'Turn on', () => switchWebhook(webhook)),
    webhookButton(webhook, 'new secret', 'Make a new secret for', () => renewSigningSecret(webhook)),
    webhookButton(webhook, 'delete', 'Delete', () => deleteWebhook(webhook)));
  return row;
}

async function refreshWebhooks() {
  if (!holdsAny(currentUser, 'webhooks.manage')) return;
  try {
    const { webhooks, events } = await accountRequest('GET', '/api/webhooks');
    const firstTime = !webhookEventsOffered.length;
    webhookEventsOffered = events;
    if (firstTime) editWebhook(null);
    webhookEls.list.replaceChildren(...webhooks.map(webhookRow));
    if (!webhooks.length) webhookEls.list.append(webhookElement('li', 'settings-hint', 'no webhooks yet'));
  } catch (e) {
    webhookEls.list.replaceChildren(webhookElement('li', 'settings-hint error', e.message));
  }
}

async function saveWebhook() {
  const body = webhookBody();
  if (editedWebhookId) {
    const saved = await accountRequest('PATCH', `/api/webhooks/${encodeURIComponent(editedWebhookId)}`, body);
    showWebhookNote(`saved ${saved.name}`, 'ok');
  } else {
    const made = await accountRequest('POST', '/api/webhooks', body);
    showWebhookSecret(made.secret);
    showWebhookNote(`added ${made.name}: copy the secret now, starfire does not show it again`, 'ok');
  }
  editWebhook(null);
  await refreshWebhooks();
}

webhookEls.cancel.onclick = () => { editWebhook(null); showWebhookNote(''); webhookEls.name.focus(); };
webhookEls.copy.onclick = async () => {
  try {
    await navigator.clipboard.writeText(webhookEls.secret.value);
    showWebhookNote('copied', 'ok');
  } catch {
    webhookEls.secret.select();
    showWebhookNote('select the secret and copy it yourself', 'error');
  }
};
webhookEls.form.addEventListener('submit', async event => {
  event.preventDefault();
  showWebhookSecret('');
  webhookEls.submit.disabled = true;
  await runWebhookAction(saveWebhook);
  webhookEls.submit.disabled = false;
});
