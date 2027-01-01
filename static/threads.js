'use strict';

const THREADS_POLL_MS = 2000;
const THREAD_CLOCK_MS = 1000;

const threadsView = { timer: null, clock: null, known: null, cards: new Map(), approvals: new Map(), opener: null, notices: new Map() };

function threadElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function threadButton(label, className, onClick, action = '') {
  const button = threadElement('button', className, label);
  button.type = 'button';
  button.dataset.action = action;
  button.onclick = onClick;
  return button;
}

function announceThreads(text) {
  $('threadsAnnouncer').textContent = text;
}

function placeOfAnswers(approval) {
  const { left, top } = approval.buttons[0].getBoundingClientRect();
  return `${Math.round(left)},${Math.round(top)}`;
}

function holdApproval(approval) {
  approval.guard = answerGuard();
  holdAnswers(approval.element, approval.buttons, approval.guard);
}

function focusedThreadControl() {
  const element = document.activeElement;
  const [threadId] = [...threadsView.cards].find(([, card]) => element && card.element.contains(element)) || [];
  return threadId ? { element, threadId, action: element.dataset.action } : null;
}

function sameThreadControl({ element, threadId, action }) {
  const card = threadsView.cards.get(threadId);
  if ($('threadsList').contains(element)) return element;
  if (!card || !action) return null;
  return [...card.element.querySelectorAll('button')].find(button => button.dataset.action === action);
}

function restThreadsFocus() {
  $('threadsTitle').focus({ preventScroll: true });
}

function changeThreadsView(change) {
  const focused = focusedThreadControl();
  const places = new Map([...threadsView.approvals.values()].map(approval => [approval, placeOfAnswers(approval)]));
  change();
  places.forEach((place, approval) => {
    if (placeOfAnswers(approval) !== place) holdApproval(approval);
  });
  if (!focused || document.activeElement === focused.element) return;
  const control = sameThreadControl(focused);
  if (control) control.focus({ preventScroll: true });
  else restThreadsFocus();
}

function showThreadsText(id, text) {
  changeThreadsView(() => { $(id).textContent = text; });
}

async function postThreadAction(url, body) {
  return apiJson(url, { method: 'POST', body });
}

function noteOnThread(thread, text) {
  threadsView.notices.set(thread.id, text);
  announceThreads(text);
}

async function actOnThread(thread, action) {
  try {
    await action();
  } catch (failure) {
    noteOnThread(thread, failure.message);
  }
  await refreshThreads();
}

function approvalBlock(thread, approval) {
  const block = threadElement('div', 'diff-card thread-approval');
  block.append(threadElement('div', 'diff-card-header', approvalLabel(approval)));
  shellApprovalNotes(approval).forEach(note => {
    const line = threadElement('div', 'diff-card-source approval-untrusted', note);
    line.setAttribute('role', 'note');
    block.append(line);
  });
  const shown = threadElement('pre', 'approval-text', approval.text);
  shown.tabIndex = 0;
  block.append(shown);
  const buttons = [];
  const entry = { element: block, buttons, guard: answerGuard(), shown: JSON.stringify(approval) };
  const decide = approved => {
    if (!entry.guard.isReady()) return;
    restThreadsFocus();
    buttons.forEach(button => { button.disabled = true; });
    actOnThread(thread, async () => {
      try {
        await postThreadAction(approvalUrl(approval, approved));
      } catch (failure) {
        buttons.forEach(button => { button.disabled = false; });
        holdApproval(entry);
        throw failure;
      }
      noteOnThread(thread, approved ? 'Approved' : 'Rejected, so it will not run');
    });
  };
  buttons.push(threadButton('approve', 'btn send', () => decide(true)),
    threadButton('reject', 'btn ghost', () => decide(false)));
  const row = threadElement('div', 'diff-card-actions');
  row.append(...buttons);
  block.append(row);
  flashNewQuestion(block, buttons, entry.guard);
  return entry;
}

function approvalEntry(thread, approval) {
  const key = `${approval.type}:${approval.id}`;
  const known = threadsView.approvals.get(key);
  if (known && known.shown === JSON.stringify(approval)) return known;
  const entry = approvalBlock(thread, approval);
  threadsView.approvals.set(key, entry);
  return entry;
}

async function addAnswerToChat(thread, chat) {
  if (busy) throw new Error('Wait for the reply being written to finish, then add it.');
  const added = await postThreadAction(`/api/threads/${encodeURIComponent(thread.id)}/deliver`, { chat });
  noteOnThread(thread, 'Added as quoted text');
  if (added.chat_id === currentSessionId) await openSession(currentSessionId);
}

function threadStepsLine(thread) {
  const shownSteps = () => usableSteps({ steps: threadSteps(threadsView.known.find(({ id }) => id === thread.id) || thread) }).steps;
  const shownLine = () => threadsView.cards.get(thread.id)?.element.querySelector('.steps-line');
  const isRunning = thread.status === 'running';
  const workedMs = threadWorkedMs(thread, Date.now());
  const finishedText = workedMs === null ? 'Steps' : thoughtForText(workedMs);
  const line = stepsLineFor(shownSteps, isRunning ? runningStepText(shownSteps()) || THINKING_TEXT : finishedText, shownLine);
  line.button.dataset.action = 'steps';
  if (!isRunning) return line.button;
  const seconds = threadElement('span', 'steps-seconds');
  seconds.dataset.started = thread.started;
  seconds.setAttribute('aria-hidden', 'true');
  line.button.classList.add('running');
  line.button.append(seconds);
  return line.button;
}

function showThreadSeconds() {
  for (const seconds of $('threadsList').querySelectorAll('.steps-seconds')) {
    const workedMs = threadWorkedMs({ status: 'running', started: seconds.dataset.started }, Date.now());
    seconds.textContent = workedMs === null ? '' : durationText(workedMs);
  }
}

function threadCard(thread) {
  const card = threadElement('li', `thread-card thread-${thread.status}`);
  card.dataset.threadId = thread.id;
  card.append(threadElement('h3', 'thread-title', threadHeading(thread)));
  card.append(threadElement('p', 'thread-status', threadStatusWords(thread)));
  if (thread.question) card.append(threadElement('p', 'thread-question', thread.question));
  if (thread.steps.length) card.append(threadStepsLine(thread));
  if (thread.answer) card.append(threadElement('blockquote', 'thread-answer', thread.answer));
  if (thread.note) card.append(threadElement('p', 'thread-note', thread.note));
  const notice = threadsView.notices.get(thread.id);
  if (notice) card.append(threadElement('p', 'thread-note', notice));
  thread.approvals.forEach(approval => card.append(approvalEntry(thread, approval).element));

  const actions = threadElement('div', 'thread-actions');
  if (thread.status === 'running') {
    actions.append(threadButton('Stop', 'btn ghost', event => {
      restThreadsFocus();
      event.target.disabled = true;
      actOnThread(thread, async () => {
        const outcome = await postThreadAction(`/api/threads/${encodeURIComponent(thread.id)}/stop`);
        noteOnThread(thread, stopOutcomeWords(outcome));
      });
    }, 'stop'));
  }
  deliveryChoices(thread).forEach(choice => {
    actions.append(threadButton(choice.label, 'btn ghost',
      () => actOnThread(thread, () => addAnswerToChat(thread, choice.chat)), `add-${choice.chat}`));
  });
  if (thread.chat_id && thread.title !== 'deleted chat') {
    actions.append(threadButton('Open chat', 'btn ghost', async () => {
      closeThreads();
      await openSession(thread.chat_id);
    }, 'open'));
  }
  card.append(actions);
  return card;
}

function renderThreads(threads) {
  const list = $('threadsList');
  const kept = new Map();
  threads.forEach((thread, index) => {
    const signature = JSON.stringify([thread, threadsView.notices.get(thread.id)]);
    let entry = threadsView.cards.get(thread.id);
    if (!entry || entry.signature !== signature) {
      const element = threadCard(thread);
      if (entry) entry.element.replaceWith(element);
      entry = { element, signature };
    }
    if (list.children[index] !== entry.element) list.insertBefore(entry.element, list.children[index] || null);
    kept.set(thread.id, entry);
  });
  threadsView.cards.forEach((entry, id) => { if (!kept.has(id)) entry.element.remove(); });
  threadsView.cards = kept;
  threadsView.approvals.forEach((approval, key) => {
    if (!list.contains(approval.element)) threadsView.approvals.delete(key);
  });
  $('threadsEmpty').hidden = threads.length > 0;
}

async function refreshThreads() {
  if ($('threadsModal').hidden) return;
  try {
    const { threads } = await apiJson('/api/threads');
    const news = threadAnnouncements(threadsView.known, threads);
    threadsView.known = threads;
    changeThreadsView(() => {
      renderThreads(threads);
      showThreadSeconds();
      $('threadsProblem').textContent = '';
    });
    redrawOpenSteps();
    if (news.length) announceThreads(news.join('. '));
  } catch (failure) {
    showThreadsText('threadsProblem', `Could not load threads: ${failure.message}`);
  }
}

async function pollThreads() {
  clearTimeout(threadsView.timer);
  await refreshThreads();
  clearTimeout(threadsView.timer);
  if (!$('threadsModal').hidden) threadsView.timer = setTimeout(pollThreads, THREADS_POLL_MS);
}

async function listChatsToAsk() {
  const select = $('askChatSelect');
  try {
    const { sessions } = await apiJson('/api/chat/sessions');
    select.replaceChildren(new Option('Choose a chat to ask', ''));
    chatsToAsk(sessions, currentSessionId, currentProjectId())
      .forEach(session => select.append(new Option(session.title, session.id)));
  } catch (failure) {
    showThreadsText('askProblem', `Could not load your chats: ${failure.message}`);
  }
}

async function askAnotherChat(event) {
  event.preventDefault();
  const question = $('askQuestion').value;
  const askedChatId = $('askChatSelect').value;
  const temporary = isTemporaryChat();
  const problem = askProblem({ currentChatId: currentSessionId, temporary, askedChatId, question });
  showThreadsText('askProblem', problem);
  if (problem) return;
  const model = currentModel();
  $('askSendBtn').disabled = true;
  try {
    await postThreadAction('/api/threads/questions', {
      from_chat: currentSessionId, to_chat: askedChatId, question,
      endpoint_id: model ? model.endpoint_id : '', model: model ? model.id : '',
    });
    $('askQuestion').value = '';
    announceThreads('Question sent');
    await pollThreads();
  } catch (failure) {
    showThreadsText('askProblem', failure.message);
  } finally {
    $('askSendBtn').disabled = false;
  }
}

function forgetShownThreads() {
  threadsView.cards.forEach(card => card.element.remove());
  threadsView.cards.clear();
  threadsView.approvals.clear();
}

function openThreads() {
  threadsView.opener = document.activeElement;
  forgetShownThreads();
  $('threadsModal').hidden = false;
  $('askProblem').textContent = '';
  $('threadsCloseBtn').focus();
  listChatsToAsk();
  clearInterval(threadsView.clock);
  threadsView.clock = setInterval(showThreadSeconds, THREAD_CLOCK_MS);
  pollThreads();
}

function closeThreads() {
  $('threadsModal').hidden = true;
  clearTimeout(threadsView.timer);
  clearInterval(threadsView.clock);
  if (threadsView.opener) threadsView.opener.focus();
}

function keepFocusInThreads(event) {
  if (event.key === 'Escape') {
    event.preventDefault();
    closeThreads();
    return;
  }
  if (event.key !== 'Tab') return;
  const reachable = [...$('threadsModal').querySelectorAll('button, select, textarea, pre[tabindex]')]
    .filter(element => !element.disabled && element.offsetParent !== null);
  const edge = event.shiftKey ? reachable[0] : reachable[reachable.length - 1];
  const leavesFromTitle = event.shiftKey && document.activeElement === $('threadsTitle');
  if (document.activeElement !== edge && !leavesFromTitle) return;
  event.preventDefault();
  (event.shiftKey ? reachable[reachable.length - 1] : reachable[0]).focus();
}

$('threadsBtn').onclick = openThreads;
$('threadsCloseBtn').onclick = closeThreads;
$('threadsModal').addEventListener('click', event => { if (event.target === $('threadsModal')) closeThreads(); });
$('threadsModal').addEventListener('keydown', keepFocusInThreads);
$('askForm').addEventListener('submit', askAnotherChat);
