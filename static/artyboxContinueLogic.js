'use strict';

const ARTYBOX_CONTINUE = { ready: 'artybox.continue.ready', offer: 'artybox.continue.offer', taken: 'artybox.continue.taken', refused: 'artybox.continue.refused' };
const ARTYBOX_CONTINUE_VERSION = 1;
const ARTYBOX_LIMITS = { messages: 59, messageChars: 20000, allChars: 200000, titleChars: 120 };
const ARTYBOX_READY_WAIT_MS = 2 * 60 * 1000;
const ARTYBOX_ANSWER_WAIT_MS = 2 * 60 * 1000;
const ARTYBOX_CLOSED_CHECK_MS = 1000;
const artyBoxModelWords = typeof withoutCutOffNote === 'function' ? withoutCutOffNote : require('./uiLogic.js').withoutCutOffNote;
const LEADING_HALF_CHARACTER = /[\uD800-\uDBFF]$/;
const ARTYBOX_OUTCOMES = {
  taken: { text: 'ArtyBox took this chat.', kind: 'info' },
  refused: { text: 'ArtyBox did not take this chat.', kind: 'error' },
  blocked: { text: 'The browser did not open a tab for ArtyBox. Allow pop-ups for starfire, then try again.', kind: 'error' },
  unopenable: { text: 'This page could not open the address of ArtyBox. Ask an admin to check it under Settings > Connections.', kind: 'error' },
  closed: { text: 'ArtyBox did not take this chat: its tab was closed, or it cannot be reached from this page.', kind: 'error' },
  silent: { text: 'ArtyBox did not ask for this chat, so nothing was sent. Check that it is running and up to date.', kind: 'error' },
  unanswered: { text: 'ArtyBox was given this chat but did not say that it took it.', kind: 'error' },
  desktop: { text: 'The desktop app cannot hand a chat to ArtyBox. Open starfire in your browser and use the button there.', kind: 'error' },
  unchecked: { text: 'The server did not say what of this chat may leave, so nothing was sent. Try again.', kind: 'error' },
  empty: { text: 'There is nothing in this chat to continue yet.', kind: 'error' },
};

function cutText(text, limit) {
  return text.length > limit ? text.slice(0, limit).replace(LEADING_HALF_CHARACTER, '') : text;
}

function visibleMessages(messages) {
  return messages
    .filter(message => message && (message.role === 'user' || message.role === 'assistant'))
    .map(message => ({ role: message.role, content: message.role === 'user' ? message.display ?? message.content : artyBoxModelWords(message.content),
      ...(message.created ? { created: message.created } : {}) }))
    .filter(message => typeof message.content === 'string' && message.content.trim());
}

function chatForArtyBox(title, messages) {
  const visible = visibleMessages(messages);
  const kept = [];
  let chars = 0;
  let shortened = 0;
  for (const message of [...visible].reverse()) {
    const content = cutText(message.content, ARTYBOX_LIMITS.messageChars);
    if (kept.length === ARTYBOX_LIMITS.messages || chars + content.length > ARTYBOX_LIMITS.allChars) break;
    chars += content.length;
    if (content.length < message.content.length) shortened += 1;
    kept.unshift({ role: message.role, content });
  }
  return {
    offer: { type: ARTYBOX_CONTINUE.offer, version: ARTYBOX_CONTINUE_VERSION,
      title: cutText(typeof title === 'string' ? title : '', ARTYBOX_LIMITS.titleChars), messages: kept },
    leftOut: visible.length - kept.length, shortened,
  };
}

function openedArtyBox(page, address) {
  try {
    return { origin: new URL(address).origin, opened: page.open(address + '#continue', '_blank') };
  } catch (_) {
    return null;
  }
}

function handOverToArtyBox({ page, address, offer }) {
  const tab = openedArtyBox(page, address);
  if (!tab) return Promise.resolve('unopenable');
  const { origin, opened } = tab;
  if (!opened) return Promise.resolve('blocked');
  return new Promise(resolve => {
    let hasOffered = false;
    let waiting = null;
    let closedCheck = null;
    const finish = outcome => {
      page.clearTimeout(waiting);
      page.clearInterval(closedCheck);
      page.removeEventListener('message', hear);
      resolve(outcome);
    };
    const hear = event => {
      const said = event.data;
      if (event.source !== opened || event.origin !== origin) return;
      if (!said || typeof said !== 'object' || said.version !== ARTYBOX_CONTINUE_VERSION) return;
      if (said.type === ARTYBOX_CONTINUE.ready && !hasOffered) {
        hasOffered = true;
        page.clearTimeout(waiting);
        waiting = page.setTimeout(() => finish('unanswered'), ARTYBOX_ANSWER_WAIT_MS);
        if (offer instanceof Promise) offer.then(made => (made ? opened.postMessage(made, origin) : finish('empty')), () => finish('unchecked'));
        else opened.postMessage(offer, origin);
      } else if (hasOffered && said.type === ARTYBOX_CONTINUE.taken) finish('taken');
      else if (hasOffered && said.type === ARTYBOX_CONTINUE.refused) finish('refused');
    };
    page.addEventListener('message', hear);
    waiting = page.setTimeout(() => finish('silent'), ARTYBOX_READY_WAIT_MS);
    closedCheck = page.setInterval(() => { if (opened.closed) finish('closed'); }, ARTYBOX_CLOSED_CHECK_MS);
  });
}

function artyBoxOutcome(outcome, { leftOut = 0, shortened = 0 } = {}) {
  const { text, kind } = ARTYBOX_OUTCOMES[outcome];
  if (outcome !== 'taken') return { text, kind };
  const notes = [
    leftOut ? `The oldest ${leftOut === 1 ? 'message was' : `${leftOut} messages were`} left out.` : '',
    shortened ? `${shortened === 1 ? 'One long message was' : `${shortened} long messages were`} cut short.` : '',
  ];
  return { text: [text, ...notes].filter(Boolean).join(' '), kind };
}

if (typeof module !== 'undefined') {
  module.exports = { ARTYBOX_LIMITS, ARTYBOX_READY_WAIT_MS, ARTYBOX_ANSWER_WAIT_MS, chatForArtyBox, handOverToArtyBox, artyBoxOutcome, visibleMessages };
}
