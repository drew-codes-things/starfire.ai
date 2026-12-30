'use strict';

const ARTY_HELD_POLL_MS = 1500;
let artyWaitAsked = 0;
let artyHeldTimer = null;
let artyHeldWatch = 0;
let artyHeldState = { items: [], failures: 0 };
let artyRatingQueue = Promise.resolve();

function artyIsAdmin() {
  return document.body.classList.contains('is-admin');
}

function modelIsArty(model) {
  return !!model && model.is_arty === true;
}

async function artyLiveAsk(path, method = 'GET', body = undefined) {
  const r = await fetch(path, {
    method,
    ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  });
  if (!r.ok) throw new Error(await failureMessage(r, `Arty did not answer (error ${r.status})`));
  return r.json();
}

function hideArtyWait() {
  artyWaitAsked += 1;
  $('artyWaitNote').hidden = true;
  $('artyWaitNote').textContent = '';
}

async function showArtyWait(model) {
  hideArtyWait();
  if (!modelIsArty(model)) return;
  const asked = artyWaitAsked;
  let note = '';
  try {
    note = artyWaitNote(await artyLiveAsk('/api/arty-wait'), artyIsAdmin());
  } catch (_) {
    return;
  }
  if (asked !== artyWaitAsked || !note) return;
  $('artyWaitNote').textContent = note;
  $('artyWaitNote').hidden = false;
}

function artyHeldButton(item) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn ghost';
  button.textContent = 'Undo';
  button.setAttribute('aria-label', `Undo: ${item.summary || item.tool}`);
  button.onclick = async () => {
    button.disabled = true;
    try {
      await artyLiveAsk(`/api/arty-live/held/${encodeURIComponent(item.id)}/undo`, 'POST');
    } catch (e) {
      printLine(e.message, 'info');
    }
    refreshArtyHeld(artyHeldWatch);
  };
  return button;
}

function renderArtyHeld(items, note) {
  const bar = $('artyHeldBar');
  bar.replaceChildren();
  bar.hidden = !items.length;
  for (const item of items) {
    const line = document.createElement('span');
    line.textContent = artyHeldLine(item);
    bar.append(line, artyHeldButton(item));
  }
  if (items.length && note) {
    const retrying = document.createElement('span');
    retrying.textContent = note;
    bar.append(retrying);
  }
}

function stopWatchingArtyHeld() {
  artyHeldWatch += 1;
  clearTimeout(artyHeldTimer);
  artyHeldTimer = null;
  artyHeldState = { items: [], failures: 0 };
  renderArtyHeld([], '');
}

async function pollArtyHeld() {
  try {
    return { items: artyHeldToStop((await artyLiveAsk('/api/arty-live/held')).held), failed: false };
  } catch (_) {
    return { items: [], failed: true };
  }
}

async function refreshArtyHeld(watch) {
  if (watch !== artyHeldWatch) return;
  clearTimeout(artyHeldTimer);
  const polled = await pollArtyHeld();
  if (watch !== artyHeldWatch) return;
  const next = artyHeldAfterPoll(artyHeldState, polled);
  artyHeldState = { items: next.items, failures: next.failures };
  renderArtyHeld(next.items, next.note);
  if (next.retry) artyHeldTimer = setTimeout(() => refreshArtyHeld(watch), ARTY_HELD_POLL_MS);
}

function watchArtyHeld(model) {
  stopWatchingArtyHeld();
  if (!artyIsAdmin() || !modelIsArty(model)) return;
  refreshArtyHeld(artyHeldWatch);
}

function artyRatingTarget(message) {
  const model = models.find(m => m.id === message.model && m.endpoint_id === message.endpointId);
  return artyCanRateOnArty({
    isAdmin: artyIsAdmin(), ownTools: modelIsArty(model), temporary: isTemporaryChat(),
    hasText: typeof message.content === 'string' && message.content.length > 0,
    changedByPlugins: !!(message.plugins && message.plugins.reply),
  });
}

async function keepRatingInOpenChat(message) {
  if (messages.includes(message)) return persistSession();
  const at = artyMatchingIndex(messages, message);
  if (at < 0) return;
  if (message.artyRatingId) messages[at].artyRatingId = message.artyRatingId;
  else delete messages[at].artyRatingId;
  return persistSession();
}

async function keepRatingInClosedChat(sessionId, message) {
  try {
    const r = await fetch('/api/chat/sessions/' + encodeURIComponent(sessionId));
    if (!r.ok) return;
    const updated = artyWithRatingId((await r.json()).messages, message);
    if (!updated) return;
    await fetch('/api/chat/sessions/' + encodeURIComponent(sessionId), {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ messages: updated }),
    });
  } catch (_) {
    return;
  }
}

async function keepRatingInChat(sessionId, message) {
  if (!sessionId) return;
  if (currentSessionId === sessionId) return keepRatingInOpenChat(message);
  return keepRatingInClosedChat(sessionId, message);
}

async function sendArtyRating(message, chatMessages, sessionId) {
  const value = message.rating;
  if (!value) {
    if (!message.artyRatingId) return;
    const id = message.artyRatingId;
    delete message.artyRatingId;
    await artyLiveAsk(`/api/arty-live/ratings/${encodeURIComponent(id)}`, 'DELETE');
    return;
  }
  const sent = artyRatingRequest(chatMessages, message, value, withoutCutOffNote);
  if (sent) message.artyRatingId = (await artyLiveAsk('/api/arty-live/ratings', 'POST', { ...sent, session_id: sessionId || '' })).id;
}

function syncArtyRating(message) {
  if (!artyRatingTarget(message)) return;
  const sessionId = currentSessionId;
  const chatMessages = messages;
  artyRatingQueue = artyRatingQueue.then(async () => {
    try {
      await sendArtyRating(message, chatMessages, sessionId);
    } catch (e) {
      printLine("Arty didn't keep that rating: " + e.message, 'info');
    }
    await keepRatingInChat(sessionId, message);
  });
}
