'use strict';

function taskWatchBody(schedule) {
  const kind = $('taskWatchKind').value;
  if (!kind) return { schedule };
  return {
    schedule: kind === 'webhook' ? 'webhook' : schedule,
    watch: {
      kind,
      url: usesAddress(kind) ? $('taskWatchUrl').value.trim() : '',
      field: usesField(kind) ? $('taskWatchField').value.trim() : '',
      web: $('taskWatchWeb').checked,
    },
  };
}

const usesAddress = kind => kind === 'page' || kind === 'json';
const usesField = kind => kind === 'json' || kind === 'webhook';

function showTaskWatchFields() {
  const kind = $('taskWatchKind').value;
  $('taskWatchUrl').hidden = !usesAddress(kind);
  $('taskWatchField').hidden = !usesField(kind);
  $('taskWatchChoices').hidden = !kind;
}
$('taskWatchKind').onchange = showTaskWatchFields;
showTaskWatchFields();

function taskCreatedMessage(made, done = 'created') {
  if (!made.webhook) return done;
  return `${done}. Send JSON by POST to ${location.origin}${made.webhook.path} with the header ` +
    `Authorization: Bearer ${made.webhook.secret} . The secret is shown only now.`;
}

async function renewWebhookSecret(taskId) {
  if (!await confirmRemove('the current webhook secret: calls that use it are refused at once')) return;
  const result = settingsEls.taskCreateResult;
  try {
    const answer = await fetch(`/api/tasks/${taskId}/webhook-secret`, { method: 'POST' });
    const made = await answer.json().catch(() => ({}));
    if (!answer.ok) throw new Error(made.detail || 'could not renew the secret');
    result.textContent = taskCreatedMessage(made, 'renewed');
    result.className = 'settings-hint ok';
  } catch (error) {
    result.textContent = error.message;
    result.className = 'settings-hint error';
  }
}

function showTaskWatch(row, watch, taskId) {
  if (!watch) return;
  const when = iso => iso ? new Date(iso).toLocaleString() : 'never';
  const parts = [
    watch.kind === 'webhook' ? `webhook ${watch.hook_path}` : watch.url,
    usesField(watch.kind) && watch.field ? `field ${watch.field}` : '',
    watch.web ? 'may use the web, not your own data' : '',
    `last check ${when(watch.last_check)}`,
    `last change ${when(watch.last_change)}`,
    watch.reason,
    watch.value ? `value ${watch.value}` : '',
  ];
  const line = document.createElement('span');
  line.className = 'endpoint-meta task-watch';
  line.textContent = parts.filter(Boolean).join(' · ');
  row.appendChild(line);
  const run = row.querySelector('[data-act="run"]');
  if (watch.kind !== 'webhook') {
    run.textContent = 'check now';
    return;
  }
  run.dataset.act = 'renew';
  run.textContent = 'new secret';
  run.onclick = () => renewWebhookSecret(taskId);
}
