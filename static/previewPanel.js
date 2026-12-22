'use strict';

const PREVIEW_NARROW = '(max-width: 860px)';
const PREVIEW_QUIET_MS = 2000;
const PREVIEW_START_MS = 6000;
const PREVIEW_RELEASE_MS = 15000;
const PREVIEW_WATCH_MS = 500;
const PREVIEW_UNANSWERED_CHECKS = 4;
const PREVIEW_MESSAGE_LIMIT = 100;
const PREVIEW_DIALOGS = '.modal-overlay, .palette-overlay, .call-overlay';
const PREVIEW_FOCUS_RULE = 'focus-without-user-activation';
const PREVIEW_BEHIND = ['.main', '#sidebar', '#controlsPanel'];

let previewPanel = null;
let previewState = null;
let previewHeldUntil = 0;

function previewElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

function previewButton(label, className, onClick) {
  const button = previewElement('button', className, label);
  button.type = 'button';
  button.onclick = onClick;
  return button;
}

function buildPreviewPanel() {
  const panel = previewElement('aside', 'preview-panel');
  panel.id = 'previewPanel';
  panel.hidden = true;
  panel.setAttribute('aria-label', 'Code preview');

  const head = previewElement('div', 'preview-head');
  const close = previewButton('Close', 'btn ghost preview-close', closePreview);
  close.setAttribute('aria-label', 'Close preview');
  head.append(previewElement('span', 'preview-title', 'Preview'), close);

  const bar = previewElement('div', 'preview-bar');
  const run = previewButton('Run', 'btn send preview-run', runPreview);
  const stop = previewButton('Stop', 'btn ghost preview-stop', stopPreview);
  const use = previewButton('Use the preview', 'btn ghost preview-use', usePreview);
  const toggle = previewElement('label', 'theme-toggle');
  const network = previewElement('input', 'preview-network');
  network.type = 'checkbox';
  network.onchange = () => { if (previewState.frame || previewState.timer) runPreview(); };
  toggle.append(network, previewElement('span', '', 'Allow network (https)'));
  const reach = previewElement('p', 'preview-reach', `${PREVIEW_USE_HINT} ${PREVIEW_NETWORK_REACH}`);
  reach.id = 'previewReach';
  network.setAttribute('aria-describedby', reach.id);
  bar.append(run, stop, use, toggle);

  const note = previewElement('p', 'preview-note');
  note.setAttribute('role', 'status');
  const stage = previewElement('div', 'preview-stage');
  stage.addEventListener('click', usePreview);
  const code = previewElement('textarea', 'settings-textarea preview-code');
  code.spellcheck = false;
  code.setAttribute('aria-label', 'Preview code');
  const send = previewButton('Send to chat', 'btn ghost preview-send', sendPreviewToChat);

  panel.append(head, bar, reach, note, stage, code, send);
  panel.addEventListener('keydown', closeOnEscape(closePreview));
  document.getElementById('app').appendChild(panel);
  window.matchMedia(PREVIEW_NARROW).addEventListener('change', holdPageBehindPreview);
  leavePreviewOnOtherUse();
  return { panel, close, run, stop, use, network, note, stage, code };
}

function browserKeepsKeysFromUnusedFrames() {
  return !!document.featurePolicy && document.featurePolicy.features().includes(PREVIEW_FOCUS_RULE);
}

function leavePreviewOnOtherUse() {
  for (const type of ['pointerdown', 'focusin']) {
    document.addEventListener(type, event => {
      if (event.target !== previewState.frame) leavePreview();
    }, true);
  }
  const dialogs = new MutationObserver(leavePreview);
  for (const dialog of document.querySelectorAll(PREVIEW_DIALOGS)) dialogs.observe(dialog, { attributeFilter: ['hidden'] });
}

function usePreview() {
  if (previewPanel.use.disabled) return;
  if (!previewState.frame) {
    startPreview(true);
    return;
  }
  previewState.inUse = true;
  handKeyboardToPreview();
}

function handKeyboardToPreview() {
  previewState.frame.inert = false;
  previewState.frame.focus();
}

function leavePreview() {
  if (!previewState.inUse) return;
  startPreview(false);
  if (!previewState.frame) return;
  previewState.running += ' It started again because you went back to the page.';
  previewPanel.note.textContent = previewState.running;
}

function holdPageBehindPreview() {
  const covers = !!previewPanel && !previewPanel.panel.hidden && window.matchMedia(PREVIEW_NARROW).matches;
  for (const selector of PREVIEW_BEHIND) {
    const element = document.querySelector(selector);
    if (element) element.inert = covers;
  }
}

function openPreview(kind, lang, code, opener) {
  previewPanel = previewPanel || buildPreviewPanel();
  stopPreview();
  previewState = { kind, lang, opener, frame: null, inUse: false, pending: null, timer: null, heard: 0, messages: 0, unanswered: 0 };
  const runs = previewRuns(kind);
  previewPanel.network.checked = false;
  previewPanel.network.disabled = !runs;
  previewPanel.run.disabled = !runs;
  previewPanel.stage.hidden = !runs;
  previewPanel.code.value = code;
  previewPanel.panel.hidden = false;
  holdPageBehindPreview();
  if (runs) runPreview();
  else previewPanel.note.textContent = PREVIEW_MISSING[kind] + ' You can still edit the code and send it to the chat.';
  previewPanel.close.focus();
}

function runPreview() {
  if (!previewState || !previewRuns(previewState.kind)) return;
  previewState.code = previewPanel.code.value;
  startPreview(false);
}

function startPreview(inUse) {
  stopPreview();
  previewState.inUse = inUse;
  previewPanel.stop.disabled = false;
  const held = previewHeldUntil - Date.now();
  if (held <= 0) {
    startPreviewFrame();
    return;
  }
  previewPanel.note.textContent = `Waiting about ${Math.ceil(held / 1000)} seconds for the browser to end the stuck code. ` +
    'If this keeps happening, close this tab and open starfire again.';
  previewState.timer = setTimeout(startPreviewFrame, held);
}

function startPreviewFrame() {
  if (!previewState.inUse && !browserKeepsKeysFromUnusedFrames()) {
    previewState.timer = null;
    previewPanel.note.textContent = PREVIEW_RUNS_IN_USE;
    previewPanel.stop.disabled = true;
    previewPanel.use.disabled = false;
    return;
  }
  const online = previewPanel.network.checked;
  const frame = document.createElement('iframe');
  frame.setAttribute('sandbox', 'allow-scripts');
  frame.setAttribute('allow', '');
  frame.referrerPolicy = 'no-referrer';
  frame.inert = true;
  frame.title = 'Preview of untrusted code';
  frame.src = previewFrameUrl(online);
  previewState.frame = frame;
  previewState.pending = previewDocument(previewState.kind, previewState.code, online);
  previewState.heard = Date.now();
  previewState.messages = 0;
  previewState.unanswered = 0;
  previewState.timer = setInterval(watchPreview, PREVIEW_WATCH_MS);
  previewState.running = online ? PREVIEW_ONLINE_NOTE : PREVIEW_OFFLINE_NOTE;
  previewPanel.note.textContent = previewState.running;
  previewPanel.stage.appendChild(frame);
  previewPanel.use.disabled = false;
  if (previewState.inUse) handKeyboardToPreview();
}

function countChecksTheBrowserLeavesUnanswered(state) {
  if (!navigator.permissions) return;
  const answered = () => { state.unanswered = 0; };
  if (state.unanswered === 0) navigator.permissions.query({ name: 'notifications' }).then(answered, answered);
  state.unanswered += 1;
}

function watchPreview() {
  previewState.messages = 0;
  countChecksTheBrowserLeavesUnanswered(previewState);
  if (previewState.unanswered > PREVIEW_UNANSWERED_CHECKS) {
    endPreview('Ended: this preview kept the browser too busy.');
    return;
  }
  const quiet = Date.now() - previewState.heard;
  if (previewState.pending && quiet > PREVIEW_START_MS) {
    previewHeldUntil = Date.now() + PREVIEW_RELEASE_MS;
    startPreview(previewState.inUse);
  } else if (!previewState.pending) {
    const text = quiet > PREVIEW_QUIET_MS ? 'The preview is not responding. Press Stop to end it.' : previewState.running;
    if (previewPanel.note.textContent !== text) previewPanel.note.textContent = text;
  }
}

function stopPreview() {
  if (!previewPanel) return;
  if (previewState) previewState.inUse = false;
  if (previewState && (previewState.frame || previewState.timer)) {
    clearInterval(previewState.timer);
    previewState.timer = null;
    if (previewState.frame) {
      if (Date.now() - previewState.heard > PREVIEW_QUIET_MS) previewHeldUntil = Date.now() + PREVIEW_RELEASE_MS;
      previewState.frame.remove();
      previewState.frame = null;
      previewState.pending = null;
    }
    previewPanel.note.textContent = 'Stopped.';
  }
  previewPanel.stop.disabled = true;
  previewPanel.use.disabled = true;
}

function endPreview(reason) {
  stopPreview();
  previewPanel.note.textContent = reason;
}

function closePreview() {
  if (!previewPanel || previewPanel.panel.hidden) return;
  stopPreview();
  previewPanel.panel.hidden = true;
  holdPageBehindPreview();
  const opener = previewState.opener;
  if (opener && opener.isConnected) opener.focus();
  else els.input.focus();
}

function sendPreviewToChat() {
  if (busy || els.input.disabled) {
    showToast('Wait for the reply to finish, then send', 'error');
    return;
  }
  const draft = els.input.value.trim();
  const block = fencedBlock(previewState.lang || previewState.kind, previewPanel.code.value);
  closePreview();
  composerHoldsUntrustedText = true;
  els.input.value = draft ? draft + '\n\n' + block : block;
  els.input.dispatchEvent(new Event('input'));
  els.form.requestSubmit();
}

function addPreviewButton(head, lang, code) {
  if (!previewKind(lang, code.textContent)) return;
  const button = previewButton('Preview', 'preview-btn', () => {
    openPreview(previewKind(lang, code.textContent), lang, code.textContent, button);
  });
  button.title = 'Open this code in the preview panel';
  head.appendChild(button);
}

window.addEventListener('pagehide', stopPreview);

window.addEventListener('message', event => {
  const state = previewState;
  if (!state || !state.frame || event.origin !== 'null') return;
  state.messages += 1;
  if (state.messages > PREVIEW_MESSAGE_LIMIT) {
    endPreview('Ended: this preview sent this page too many messages.');
    return;
  }
  const from = state.frame.contentWindow;
  if (isPreviewMessage(event, from, PREVIEW_ALIVE)) {
    state.heard = Date.now();
  } else if (state.pending && isPreviewMessage(event, from, PREVIEW_READY)) {
    state.heard = Date.now();
    from.postMessage({ type: PREVIEW_RUN, code: state.pending }, '*');
    state.pending = null;
  }
});
