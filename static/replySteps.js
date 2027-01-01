'use strict';

const STEP_CLOCK_MS = 1000;
const STEPS_SHEET_SCREEN = '(max-width: 860px)';
const SHEET_LEAVES_AFTER_PX = 80;
let stepsPanel = null;

function stepsNode(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function stepPageNode(page) {
  const item = stepsNode('li', 'step-page');
  const address = stepLink(page);
  if (!address) return item;
  const link = stepsNode('a', 'step-card');
  link.href = address.href;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  if (address.title) link.append(stepsNode('span', 'step-title', address.title));
  link.append(stepsNode('span', 'step-site', address.host));
  item.append(link);
  return item;
}

function stepHeadNode(step, pages, folded) {
  if (!pages) return stepsNode('div', 'step-head');
  const head = stepsNode('button', 'step-head step-fold');
  head.type = 'button';
  const showPages = () => {
    pages.hidden = folded.has(step.id);
    head.setAttribute('aria-expanded', String(!pages.hidden));
  };
  head.onclick = () => {
    if (!folded.delete(step.id)) folded.add(step.id);
    showPages();
  };
  showPages();
  return head;
}

function stepPagesNode(step) {
  if (!step.pages) return null;
  const pages = stepsNode('ul', 'step-pages');
  pages.append(...step.pages.map(stepPageNode));
  return pages;
}

function stepNode(step, folded = new Set()) {
  const item = stepsNode('li', 'step');
  item.dataset.state = step.state;
  item.dataset.kind = step.kind;
  const pages = stepPagesNode(step);
  const head = stepHeadNode(step, pages, folded);
  head.append(stepsNode('span', 'step-label', stepLabelText(step)));
  if (STEP_STATE_WORDS[step.state] && step.state !== 'failed') head.append(stepsNode('span', step.state === 'running' ? 'step-state sr-only' : 'step-state', STEP_STATE_WORDS[step.state]));
  if (stepFactsText(step)) head.append(stepsNode('span', 'step-facts', stepFactsText(step)));
  item.append(head);
  if (step.now) item.append(stepsNode('div', 'step-detail', step.now.label));
  if (step.detail) item.append(stepsNode('div', 'step-detail', step.detail));
  for (const words of step.said || []) item.append(stepsNode('div', 'step-detail', words));
  if (pages) item.append(pages);
  return item;
}

function fillStepsPanel(steps) {
  const { list, drawn, close, folded } = stepsPanel;
  const focused = list.contains(document.activeElement) ? document.activeElement : null;
  const focusedRow = focused && [...list.children].findIndex(row => row.contains(focused));
  const rows = stepRows(steps);
  rows.forEach((step, at) => {
    const looks = JSON.stringify(step);
    if (drawn[at] === looks) return;
    drawn[at] = looks;
    const node = stepNode(step, folded);
    if (list.children[at]) list.children[at].replaceWith(node);
    else list.append(node);
  });
  drawn.length = rows.length;
  while (list.children.length > rows.length) list.lastElementChild.remove();
  if (!focused || list.contains(document.activeElement)) return;
  const sameRow = list.children[focusedRow];
  ((sameRow && sameRow.querySelector('.step-fold')) || close).focus();
}

function redrawOpenSteps() {
  if (stepsPanel && stepsPanel.line) fillStepsPanel(stepsPanel.line.steps());
}

function isBackButtonHeld() {
  return !!history.state && history.state.showsSteps === true;
}

function holdBackButton() {
  if (!window.matchMedia(STEPS_SHEET_SCREEN).matches || isBackButtonHeld()) return;
  history.pushState({ showsSteps: true }, '');
}

function giveBackHeldBackButton() {
  if (isBackButtonHeld() && stepsPanel.overlay.hidden) history.back();
}

function closeStepsOnBack() {
  if (!isBackButtonHeld()) closeSteps();
  showChatAddress();
  giveBackHeldBackButton();
}

function closeSteps() {
  const { overlay, line } = stepsPanel;
  if (overlay.hidden) return;
  overlay.hidden = true;
  stepsPanel.putBack();
  stepsPanel.line = null;
  if (isBackButtonHeld()) history.back();
  line.button.setAttribute('aria-expanded', 'false');
  const shownAgain = line.button.isConnected ? line.button : line.redrawn();
  (shownAgain || els.input).focus();
}

function openSteps(line) {
  if (!stepsPanel) stepsPanel = buildStepsPanel();
  stepsPanel.line = line;
  stepsPanel.drawn = [];
  stepsPanel.folded.clear();
  stepsPanel.list.replaceChildren();
  fillStepsPanel(line.steps());
  line.button.setAttribute('aria-expanded', 'true');
  stepsPanel.overlay.hidden = false;
  holdBackButton();
  stepsPanel.close.focus();
}

function swipeAway(modal, body, close) {
  let finger = null;
  let startY = 0;
  let pulled = 0;
  const letGo = () => {
    for (const [type, listener] of Object.entries(followed)) if (finger) finger.removeEventListener(type, listener);
    finger = null;
    pulled = 0;
    modal.classList.remove('pulled');
    modal.style.transform = '';
  };
  const pull = event => {
    const moved = event.touches[0].clientY - startY;
    if (!pulled && moved <= 0) {
      if (moved < 0) letGo();
      return;
    }
    event.preventDefault();
    pulled = Math.max(1, moved);
    modal.classList.add('pulled');
    modal.style.transform = `translateY(${pulled}px)`;
  };
  const lift = () => {
    const leaves = pulled > SHEET_LEAVES_AFTER_PX;
    letGo();
    if (leaves) close();
  };
  const followed = { touchmove: pull, touchend: lift, touchcancel: letGo };
  modal.addEventListener('touchstart', event => {
    letGo();
    const canPull = window.matchMedia(STEPS_SHEET_SCREEN).matches && event.touches.length === 1
      && (body.scrollTop <= 0 || !body.contains(event.target));
    if (!canPull) return;
    finger = event.target;
    startY = event.touches[0].clientY;
    for (const [type, listener] of Object.entries(followed)) finger.addEventListener(type, listener, { passive: false });
  }, { passive: false });
  return letGo;
}

function buildStepsPanel() {
  const overlay = stepsNode('div', 'modal-overlay');
  overlay.id = 'stepsModal';
  overlay.hidden = true;
  const modal = stepsNode('div', 'modal steps-modal');
  modal.tabIndex = -1;
  modal.setAttribute('role', 'dialog');
  modal.setAttribute('aria-modal', 'true');
  modal.setAttribute('aria-labelledby', 'stepsTitle');
  const header = stepsNode('div', 'modal-header');
  const title = stepsNode('span', '', 'Summary');
  title.id = 'stepsTitle';
  const close = stepsNode('button', 'btn ghost modal-close');
  close.type = 'button';
  close.title = 'Close';
  close.setAttribute('aria-label', 'Close summary');
  close.innerHTML = '<svg class="icon" aria-hidden="true"><use href="#i-close"/></svg>';
  close.onclick = closeSteps;
  header.append(title, close);
  const body = stepsNode('div', 'modal-body');
  const list = stepsNode('ol', 'steps-list');
  body.append(list);
  modal.append(header, body);
  overlay.append(modal);
  overlay.onclick = event => { if (event.target === overlay) closeSteps(); };
  overlay.onkeydown = event => {
    if (event.key !== 'Escape') return;
    event.preventDefault();
    closeSteps();
  };
  const putBack = swipeAway(modal, body, closeSteps);
  window.addEventListener('popstate', closeStepsOnBack);
  window.addEventListener('load', giveBackHeldBackButton);
  document.body.appendChild(overlay);
  return { overlay, close, list, putBack, line: null, drawn: [], folded: new Set() };
}

function stepsLineFor(steps, text, redrawn) {
  const button = stepsNode('button', 'steps-line');
  button.type = 'button';
  button.setAttribute('aria-haspopup', 'dialog');
  button.setAttribute('aria-expanded', 'false');
  const words = stepsNode('span', 'steps-words', text);
  button.append(words);
  const line = { button, words, steps, redrawn };
  button.onclick = () => openSteps(line);
  return line;
}

function stepsButtonOf(index) {
  const content = els.output.querySelector(`[data-msg-index="${index}"]`);
  return content && content.parentElement.querySelector('.steps-line');
}

function showSavedSteps(row, content, raw) {
  const saved = usableSteps(raw);
  if (!saved.steps.length) return;
  const line = stepsLineFor(() => saved.steps, finishedLineText(saved.steps, saved.ms), () => stepsButtonOf(content.dataset.msgIndex));
  row.insertBefore(line.button, content);
}

function showLiveSteps(output, index, earlierMs = 0, isArty = () => false, redrawn = () => stepsButtonOf(index)) {
  const list = createStepList({ now: () => performance.now(), earlierMs });
  const line = stepsLineFor(() => list.withWhatWasSaid(list.steps()), THINKING_TEXT, redrawn);
  line.button.classList.add('running');
  const seconds = stepsNode('span', 'steps-seconds');
  seconds.setAttribute('aria-hidden', 'true');
  line.button.append(seconds);
  let clock = null;
  let labelTimer = null;
  const stopTimers = () => {
    clearInterval(clock);
    clearTimeout(labelTimer);
    clock = null;
  };
  const tick = () => {
    seconds.textContent = durationText(list.elapsed());
    if (!line.button.isConnected) stopTimers();
  };
  const startClock = () => {
    clock = setInterval(tick, STEP_CLOCK_MS);
    seconds.textContent = durationText(list.elapsed());
  };
  output.append(line.button);
  startClock();

  const redraw = () => { if (stepsPanel && stepsPanel.line === line) fillStepsPanel(line.steps()); };
  let artyLine = plainStepLine(performance.now());
  const artyLineText = () => {
    clearTimeout(labelTimer);
    artyLine = nextStepLine(artyLine, list.steps(), performance.now());
    if (artyLine.changesIn !== null && line.button.isConnected) labelTimer = setTimeout(nameRunningStep, artyLine.changesIn);
    return artyLine.text;
  };
  const nameRunningStep = () => {
    const text = isArty() ? artyLineText() : runningStepText(list.steps());
    if (text && text !== line.words.textContent) line.words.textContent = text;
  };
  return {
    take(event) { list.take(event); nameRunningStep(); redraw(); },
    takeFolderStep(text) {
      const isTaken = list.takeFolderStep(text);
      redraw();
      return isTaken;
    },
    startTool: list.startTool,
    endTool(reason) { list.endTool(reason); redraw(); },
    moveInto(row, content) {
      const hadFocus = document.activeElement === line.button;
      row.insertBefore(line.button, content);
      if (hadFocus) line.button.focus();
      if (clock !== null) return;
      startClock();
      nameRunningStep();
    },
    record: () => list.record(),
    end() {
      stopTimers();
      const kept = list.record();
      const hasPlace = line.button.closest('.line-row, .compare-column') || (line.button.isConnected && list.ranTools());
      if (!kept || !hasPlace) {
        line.button.remove();
        return;
      }
      line.steps = () => list.withWhatWasSaid(kept.steps);
      line.button.classList.remove('running');
      seconds.remove();
      line.words.textContent = finishedLineText(kept.steps, kept.ms);
      redraw();
    },
  };
}

if (typeof document !== 'undefined' && document.body) {
  stepsPanel = buildStepsPanel();
}

if (typeof module !== 'undefined') {
  module.exports = { stepNode, showLiveSteps, showSavedSteps, openSteps, closeSteps, redrawOpenSteps };
}
