'use strict';

const CUT_SHORT_NOTE = '(This reply was cut short because the server stopped while writing it.)';
const RECONNECT_EVERY_MS = 2000;
const RECONNECT_ATTEMPTS = 30;
const EXPECTED_REPLY_CHECK_MS = 1000;
const NOT_SAVED_NOTE = 'a reply is being written in this chat, so your change was not saved';

let expectedReplyTimer = null;

function sameWords(first, second) {
  return first.role === second.role && first.content === second.content;
}

function serverHasMore(local, server) {
  return server.length > local.length && local.every((message, index) => sameWords(message, server[index]));
}

function shouldAdopt(local, session) {
  const running = session.running_reply;
  if (running && running.reply_index === session.messages.length) return true;
  return serverHasMore(local, session.messages);
}

function withPartialText(serverMessages, index, partial) {
  const placed = serverMessages[index];
  if (!partial || !placed || !placed.cutShort) return serverMessages;
  const messages = [...serverMessages];
  messages[index] = { ...placed, content: partial + '\n\n' + CUT_SHORT_NOTE };
  return messages;
}

async function fetchSession(sessionId, signal) {
  const response = await fetch('/api/chat/sessions/' + encodeURIComponent(sessionId), { signal });
  return response.ok ? response.json() : null;
}

function isEditingMessage() {
  return !!els.output.querySelector('.edit-textarea');
}

function looksAgainLater(session) {
  clearTimeout(expectedReplyTimer);
  if (!session.reply_expected && !(session.running_reply && isEditingMessage())) return false;
  expectedReplyTimer = setTimeout(() => catchUpWithServer(), EXPECTED_REPLY_CHECK_MS);
  return true;
}

function followSession(session) {
  if (!looksAgainLater(session)) followRunningReply(session.running_reply, session.running_reply_ms);
}

function adoptSession(session) {
  messages = session.messages || [];
  rerenderInPlace();
  followSession(session);
}

async function catchUpWithServer({ replace = false } = {}) {
  if (busy || !currentSessionId || isTemporaryChat()) return;
  const sessionId = currentSessionId;
  try {
    const session = await fetchSession(sessionId);
    if (!session || busy || currentSessionId !== sessionId) return;
    if (!isEditingMessage() && (replace || shouldAdopt(messages, session))) adoptSession(session);
    else looksAgainLater(session);
  } catch (_) {
    return;
  }
}

async function showRefusedSave() {
  await catchUpWithServer({ replace: true });
  printLine(NOT_SAVED_NOTE, 'err');
}

async function recoverBrokenReply(replyIndex, partial, keepWhatWasStopped) {
  const sessionId = currentSessionId;
  let brokenChat = messages;
  const isStillShown = () => currentSessionId === sessionId && messages === brokenChat;
  const signal = currentTurn ? currentTurn.signal : undefined;
  try {
    const session = await fetchSession(sessionId, signal);
    if (!session || !isStillShown()) return;
    if (session.running_reply || session.reply_expected) {
      printLine('the connection dropped, following the reply again', 'info');
      setTimeout(() => adoptSession(session), 0);
      return;
    }
    messages = brokenChat = withPartialText(session.messages || [], replyIndex, partial);
    await persistSession();
    rerenderInPlace();
  } catch (_) {
    if (!isStillShown()) return;
    if (signal && signal.aborted) return keepWhatWasStopped();
    printLine('the connection dropped: this reply will show when the server can be reached again', 'info');
    reconnectLater(sessionId, RECONNECT_ATTEMPTS);
  }
}

function reconnectLater(sessionId, attemptsLeft) {
  if (!attemptsLeft) return;
  setTimeout(async () => {
    if (currentSessionId !== sessionId) return;
    try {
      await fetchSession(sessionId);
      catchUpWithServer();
    } catch (_) {
      reconnectLater(sessionId, attemptsLeft - 1);
    }
  }, RECONNECT_EVERY_MS);
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { CUT_SHORT_NOTE, serverHasMore, shouldAdopt, withPartialText };
} else {
  window.addEventListener('focus', () => catchUpWithServer());
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') catchUpWithServer();
  });
}
