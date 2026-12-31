'use strict';

const STEP_CLOCK_MS = 1000;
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
  const link = stepsNode('a', '', address.title || address.host);
  link.href = address.href;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  item.append(link);
  if (address.title) item.append(stepsNode('span', 'step-site', address.host));
  return item;
}

function stepNode(step) {
  const item = stepsNode('li', 'step');
  item.dataset.state = step.state;
  const head = stepsNode('div', 'step-head');
  head.append(stepsNode('span', 'step-label', step.label));
  if (STEP_STATE_WORDS[step.state]) head.append(stepsNode('span', 'step-state', STEP_STATE_WORDS[step.state]));
  if (stepTimeText(step)) head.append(stepsNode('span', 'step-time', stepTimeText(step)));
  item.append(head);
  if (step.now) item.append(stepsNode('div', 'step-detail', step.now.label));
  if (step.detail) item.append(stepsNode('div', 'step-detail', step.detail));
  if (stepResultsText(step)) item.append(stepsNode('div', 'step-results', stepResultsText(step)));
  if (step.pages) {
    const pages = stepsNode('ul', 'step-pages');
    pages.append(...step.pages.map(stepPageNode));
    item.append(pages);
  }
  return item;
}

function fillStepsPanel(steps) {
  const { list, drawn, close } = stepsPanel;
  const hadFocus = list.contains(document.activeElement);
  steps.forEach((step, at) => {
    const looks = JSON.stringify(step);
    if (drawn[at] === looks) return;
    drawn[at] = looks;
    const node = stepNode(step);
    if (list.children[at]) list.children[at].replaceWith(node);
    else list.append(node);
  });
  drawn.length = steps.length;
  while (list.children.length > steps.length) list.lastElementChild.remove();
  if (hadFocus && !list.contains(document.activeElement)) close.focus();
}

function closeSteps() {
  const { overlay, line } = stepsPanel;
  if (overlay.hidden) return;
  overlay.hidden = true;
  stepsPanel.line = null;
  line.button.setAttribute('aria-expanded', 'false');
  const shownAgain = line.button.isConnected ? line.button : line.redrawn();
  (shownAgain || els.input).focus();
}

function openSteps(line) {
  if (!stepsPanel) stepsPanel = buildStepsPanel();
  stepsPanel.line = line;
  stepsPanel.drawn = [];
  stepsPanel.list.replaceChildren();
  fillStepsPanel(line.steps());
  line.button.setAttribute('aria-expanded', 'true');
  stepsPanel.overlay.hidden = false;
  stepsPanel.close.focus();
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
  const close = stepsNode('button', 'btn ghost', 'close');
  close.type = 'button';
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
  document.body.appendChild(overlay);
  return { overlay, close, list, line: null, drawn: [] };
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
  const line = stepsLineFor(() => saved.steps, workedForText(saved.ms), () => stepsButtonOf(content.dataset.msgIndex));
  row.insertBefore(line.button, content);
}

function showLiveSteps(output, index, earlierMs = 0, isArty = () => false) {
  const list = createStepList({ now: () => performance.now(), earlierMs });
  const line = stepsLineFor(list.steps, THINKING_TEXT, () => stepsButtonOf(index));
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
    takeFolderStep(text) { list.takeFolderStep(text); redraw(); },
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
      if (!kept || !line.button.closest('.line-row')) {
        line.button.remove();
        return;
      }
      line.steps = () => kept.steps;
      line.button.classList.remove('running');
      seconds.remove();
      line.words.textContent = workedForText(kept.ms);
      redraw();
    },
  };
}

if (typeof document !== 'undefined' && document.body) {
  stepsPanel = buildStepsPanel();
}

if (typeof module !== 'undefined') {
  module.exports = { stepNode, showLiveSteps, showSavedSteps, openSteps, closeSteps };
}
