'use strict';

const FOLDER_ASK_MODE = 'ask';
const FOLDER_LOOK_MODE = 'look';
const FOLDER_STEP_MARKS = { completed: 'done', failed: 'not done' };
const FOLDER_WAITING = 'Waiting for you to answer in the starfire Desktop window';
const FOLDER_OPENING = 'Opening the folder…';
const FOLDER_OPEN_FAILED = 'The folder could not be opened.';
const FOLDER_ASK_FAILED = 'The folder did not answer.';
const FOLDER_NO_PICTURES = 'Pictures cannot be sent while a folder is open. Take them off, or close the folder first.';
const FOLDER_SAID_NOTHING = 'The folder is done, without an answer in words.';

function canWorkOnFolder(bridge) {
  return Boolean(bridge) && typeof bridge.open === 'function' && typeof bridge.ask === 'function';
}

function folderStepText(event) {
  const mark = FOLDER_STEP_MARKS[event.status];
  return mark ? `${event.title} (${mark})` : '';
}

function folderFrame(value) {
  return new TextEncoder().encode(`data: ${JSON.stringify(value)}\n\n`);
}

function createFolderChat({ bridge, onChange, onNote }) {
  let folder = null;
  let chatId = '';
  let isLookOnly = false;
  let listener = null;
  let closedByLeaving = 0;
  let isOpening = false;
  let isPicking = false;

  function forget() {
    folder = null;
    chatId = '';
    isLookOnly = false;
    onChange();
  }

  function showOpening(isShown) {
    if (isOpening === isShown) return;
    isOpening = isShown;
    onChange();
  }

  function takeEvent(event) {
    if (event && event.kind === 'opening') {
      showOpening(event.isOpening === true);
      return;
    }
    if (event && event.kind === 'closed') {
      const wasOpen = folder !== null;
      forget();
      if (wasOpen && event.error) onNote(event.error);
      return;
    }
    if (listener && event) listener(event);
  }

  async function pickedFolder(model) {
    isPicking = true;
    try {
      return await bridge.open(model.endpoint_id, model.id);
    } finally {
      isPicking = false;
      showOpening(false);
    }
  }

  async function open(model, currentChatId) {
    if (isPicking) return false;
    const answer = await pickedFolder(model);
    if (!answer || !answer.ok) {
      const isQuiet = answer && ['cancelled', 'missing', 'viewer', 'busy'].includes(answer.reason);
      if (!isQuiet) onNote((answer && answer.error) || FOLDER_OPEN_FAILED);
      return false;
    }
    folder = { name: answer.folder, isLocal: answer.isLocal === true };
    chatId = currentChatId || '';
    isLookOnly = false;
    onChange();
    (answer.notes || []).forEach(onNote);
    return true;
  }

  async function close() {
    if (folder === null) return;
    forget();
    await bridge.close();
  }

  function follow(currentChatId, isSending) {
    const next = currentChatId || '';
    if (folder === null || next === chatId) return;
    if (chatId === '' && isSending) chatId = next;
    else {
      closedByLeaving += 1;
      close();
    }
  }

  function answerStream(text, model, signal) {
    return new ReadableStream({
      async start(controller) {
        let hasText = false;
        let hasStepSinceText = false;
        const send = (value) => controller.enqueue(folderFrame(value));
        const stop = () => { bridge.stop(); };
        const sayText = ({ text: words, startsAnswer }) => {
          if (hasText && (hasStepSinceText || startsAnswer === true)) send({ delta: '\n\n' });
          hasText = true;
          hasStepSinceText = false;
          send({ delta: words });
        };
        listener = (event) => {
          if (signal.aborted) return;
          if (event.kind === 'text') sayText(event);
          else if (event.kind === 'note') send({ folder_step: event.text });
          else if (event.kind === 'waiting' && event.isWaiting) send({ folder_step: FOLDER_WAITING });
          else if (event.kind === 'tool' && folderStepText(event)) {
            hasStepSinceText = true;
            send({ untrusted_read: true });
            send({ folder_step: folderStepText(event) });
          }
        };
        signal.addEventListener('abort', stop, { once: true });
        try {
          if (signal.aborted) throw new DOMException('Stopped', 'AbortError');
          const closedBefore = closedByLeaving;
          const answer = await bridge.ask(text, model.endpoint_id, model.id, isLookOnly ? FOLDER_LOOK_MODE : FOLDER_ASK_MODE);
          if (signal.aborted) throw new DOMException('Stopped', 'AbortError');
          if (closedByLeaving !== closedBefore) send({ stopped: true });
          else if (!answer || !answer.ok) send({ error: (answer && answer.error) || FOLDER_ASK_FAILED });
          else if (!hasText) send({ delta: FOLDER_SAID_NOTHING });
          controller.close();
        } catch (error) {
          controller.error(error);
        } finally {
          listener = null;
          signal.removeEventListener('abort', stop);
        }
      },
    });
  }

  function ask({ text, model, signal, hasPictures }) {
    if (hasPictures) return Response.json({ detail: FOLDER_NO_PICTURES }, { status: 400 });
    return new Response(answerStream(text, model, signal), { headers: { 'Content-Type': 'text/event-stream' } });
  }

  bridge.onEvent(takeEvent);

  return {
    open, close, follow, ask,
    isOpen: () => folder !== null,
    isOpening: () => isOpening,
    state: () => (folder === null ? null : { ...folder, isLookOnly }),
    toggleLookOnly() {
      isLookOnly = !isLookOnly;
      onChange();
    },
  };
}

function createOpeningChip(document) {
  const chip = document.createElement('span');
  chip.className = 'chip tool';
  chip.setAttribute('role', 'status');
  chip.textContent = FOLDER_OPENING;
  return chip;
}

function createFolderChip({ document, state, onLookOnly, onClose }) {
  const chip = document.createElement('span');
  chip.className = 'chip tool';
  const label = document.createElement('span');
  label.className = 'chip-label';
  label.textContent = `Folder: ${state.name}${state.isLocal ? '' : ' (online model)'}`;
  const look = document.createElement('button');
  look.type = 'button';
  look.className = 'folder-look';
  look.textContent = state.isLookOnly ? 'Look only: on' : 'Look only: off';
  look.setAttribute('aria-pressed', String(state.isLookOnly));
  look.onclick = onLookOnly;
  const close = document.createElement('button');
  close.type = 'button';
  close.textContent = '×';
  close.setAttribute('aria-label', 'Close the folder');
  close.onclick = onClose;
  chip.append(label, look, close);
  return chip;
}

if (typeof module !== 'undefined') {
  module.exports = { canWorkOnFolder, createFolderChat, createFolderChip, createOpeningChip, folderStepText, FOLDER_NO_PICTURES, FOLDER_OPENING, FOLDER_SAID_NOTHING, FOLDER_WAITING };
}
