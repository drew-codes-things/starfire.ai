'use strict';

const THREAD_STATUS_WORDS = Object.freeze({
  running: 'running', finished: 'finished', failed: 'failed', stopped: 'stopped', lost: 'lost in a restart',
});
const THREAD_KIND_WORDS = Object.freeze({ reply: 'Reply in', question: 'Question from', task: 'Task' });

function threadStatusWords(thread) {
  if (thread.status === 'running' && thread.approvals.length) return 'waiting for your approval';
  return THREAD_STATUS_WORDS[thread.status] || thread.status;
}

function threadHeading(thread) {
  const kind = THREAD_KIND_WORDS[thread.kind] || 'Work';
  if (thread.kind === 'question') return `${kind} "${thread.title}" to "${thread.asked_title}"`;
  return `${kind} "${thread.title}"`;
}

function toolWords(tool) {
  const words = tool.replace(/^mcp__[^_]+__/, '').replace(/_/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function threadSteps(thread) {
  return thread.steps.map((step, id) => ({ id, kind: 'other', label: toolWords(step.tool), state: step.state }));
}

function threadWorkedMs(thread, now) {
  const end = thread.status === 'running' ? now : Date.parse(thread.finished);
  const worked = end - Date.parse(thread.started);
  return Number.isFinite(worked) ? Math.max(0, worked) : null;
}

function approvalLabel(approval) {
  if (approval.type === 'edit') return `Write this change to ${approval.cwd}`;
  if (approval.tool === 'run_shell') return `Run this command${approval.cwd ? ` in ${approval.cwd}` : ''}`;
  return `Run this ${approval.tool.replace(/^mcp__[^_]+__/, '').replace(/_/g, ' ')} call`;
}

function approvalUrl(approval, approved) {
  const list = approval.type === 'edit' ? 'pending-edits' : 'pending-shell';
  return `/api/${list}/${encodeURIComponent(approval.id)}/${approved ? 'approve' : 'reject'}`;
}

function stopOutcomeWords(outcome) {
  const problems = Array.isArray(outcome.could_not_stop) ? outcome.could_not_stop : [];
  if (problems.length) return `${outcome.stopped ? 'Stopped, but' : 'Could not stop:'} ${problems.join('; ')}`;
  return outcome.stopped ? 'Stopped' : 'There was nothing left to stop';
}

function threadAnnouncements(previous, threads) {
  if (!previous) return [];
  const before = new Map(previous.map(thread => [thread.id, threadStatusWords(thread)]));
  return threads
    .filter(thread => before.get(thread.id) !== threadStatusWords(thread))
    .map(thread => `${threadHeading(thread)}: ${threadStatusWords(thread)}`);
}

function deliveryChoices(thread) {
  if (thread.kind !== 'question' || thread.status !== 'finished' || !thread.answer) return [];
  return [
    { chat: 'asking', label: `Add the answer to "${thread.title}"` },
    { chat: 'asked', label: `Also keep it in "${thread.asked_title}"` },
  ].filter(choice => !thread.delivered.includes(choice.chat));
}

function chatsToAsk(sessions, currentChatId, projectId) {
  return sessions.filter(session => session.id !== currentChatId && (session.project_id || '') === projectId);
}

function askProblem({ currentChatId, temporary, askedChatId, question }) {
  if (temporary) return 'Temporary and side chats are not saved, so they cannot ask another chat.';
  if (!currentChatId) return 'Open or start a saved chat first, then ask another chat from it.';
  if (!askedChatId) return 'Choose a chat to ask.';
  if (!question.trim()) return 'Write a question first.';
  return '';
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    threadStatusWords, threadHeading, threadSteps, threadWorkedMs, approvalLabel, approvalUrl, stopOutcomeWords, threadAnnouncements,
    deliveryChoices, chatsToAsk, askProblem,
  };
}
