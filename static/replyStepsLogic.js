'use strict';

const STEP_STATE_WORDS = {
  running: 'running', waiting: 'waiting for you', done: '', failed: 'failed', refused: 'refused', stopped: 'stopped',
};
const OPEN_STEP_STATES = new Set(['running', 'waiting']);
const THINKING_TEXT = 'Thinking...';
const PLAIN_LABELS = {
  thinking: 'Thinking', search: 'Search', read: 'Page', calendar: 'Calendar', mail: 'Mail', memory: 'Memory', file: 'File',
  computer: 'Computer', code: 'Code', home: 'Home', job: 'Job', check: 'Check', writing: 'Writing', other: 'Step',
};
const LABEL_STAYS_MS = 700;
const MOST_LINE_CHARS = 120;
const UNSEEN_CHARS = /(?!\s)[\p{C}\p{Default_Ignorable_Code_Point}\u2800]/gu;
const SEEN_CHAR = /[\p{L}\p{N}\p{P}\p{S}]/u;
const MOST_STEPS_SHOWN = 60;
const SAYS_IT_FAILED = /(?:did not work|didn['\u2019]t work|failed)$/i;
const FOLDER_STEP_OUTCOME = /\((not done|done)\)$/;
const UNWORKED_STEP_STATES = new Set(['failed', 'refused']);
const OWN_STEP_KINDS = new Set(['thinking', 'writing']);

function plainText(value) {
  return typeof value === 'string' ? value : '';
}

function wholeNumber(value) {
  return Number.isFinite(value) && value >= 0 ? Math.round(value) : null;
}

function stepLink(page) {
  let address = null;
  try {
    address = new URL(plainText(page && page.url));
  } catch (_) {
    return null;
  }
  if (address.protocol !== 'http:' && address.protocol !== 'https:') return null;
  return { href: address.href, host: address.host, title: plainText(page.title) };
}

function runningStepIn(joined) {
  const label = plainText(joined && joined.label);
  return label ? { now: { kind: plainText(joined.kind), label } } : {};
}

function withoutRunningStep({ now, emptied, ...step }) {
  return step;
}

function plainWordFor(kind) {
  return Object.hasOwn(PLAIN_LABELS, kind) ? PLAIN_LABELS[kind] : PLAIN_LABELS.other;
}

function usableStep(raw) {
  if (!raw || typeof raw !== 'object' || !Number.isInteger(raw.id)) return null;
  const state = Object.hasOwn(STEP_STATE_WORDS, raw.state) ? raw.state : 'done';
  const counts = Object.fromEntries(['count', 'results', 'emptied', 'unworked'].map(name => [name, wholeNumber(raw[name])]).filter(([, count]) => count !== null));
  const pages = (Array.isArray(raw.pages) ? raw.pages : []).map(stepLink).filter(Boolean);
  return {
    id: raw.id, kind: plainText(raw.kind) || 'other', label: plainText(raw.label) || plainWordFor(raw.kind), state,
    start_ms: wholeNumber(raw.start_ms) || 0, ms: wholeNumber(raw.ms),
    ...(plainText(raw.detail) ? { detail: raw.detail } : {}), ...counts, ...runningStepIn(raw.now),
    ...(pages.length ? { pages: pages.map(page => ({ site: page.host, title: page.title, url: page.href })) } : {}),
  };
}

function usableSteps(raw) {
  const listed = raw && Array.isArray(raw.steps) ? raw.steps : [];
  return { steps: listed.slice(0, MOST_STEPS_SHOWN).map(usableStep).filter(Boolean), ms: wholeNumber(raw && raw.ms) || 0 };
}

function durationText(ms) {
  const seconds = Math.floor(ms / 1000);
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}

function thoughtForText(ms) {
  return 'Thought for ' + durationText(Math.max(1000, Math.round(ms / 1000) * 1000));
}

function failuresIn(step) {
  return step.unworked === undefined ? Number(UNWORKED_STEP_STATES.has(step.state)) : step.unworked;
}

function finishedLineText(steps, ms) {
  const unworked = steps.reduce((sum, step) => sum + failuresIn(step), 0);
  if (!unworked) return thoughtForText(ms);
  return `${thoughtForText(ms)} · ${unworked === 1 ? '1 step' : `${unworked} steps`} didn't work`;
}

function runningStepText(steps) {
  const running = steps.filter(step => OPEN_STEP_STATES.has(step.state)).at(-1);
  if (!running) return '';
  const { kind, label } = running.now || running;
  if (kind === 'thinking') return THINKING_TEXT;
  return running.state === 'waiting' ? `${label}, ${STEP_STATE_WORDS.waiting}` : label;
}

function seenText(label) {
  const text = label.slice(0, MOST_LINE_CHARS).replace(UNSEEN_CHARS, '').replace(/\s+/g, ' ').trim();
  return SEEN_CHAR.test(text) ? text : '';
}

function lineTextOf(step) {
  const { kind, label } = step.now || step;
  return `${seenText(label) || plainWordFor(kind)}...`;
}

function hasPlainWord(step) {
  const { kind } = step.now || step;
  return lineTextOf(step) === `${plainWordFor(kind)}...`;
}

function stepGoingOn(steps) {
  return steps.filter(({ state }, at) => state === 'running' || (state === 'waiting' && at === steps.length - 1)).at(-1);
}

function plainStepLine(now) {
  return { id: null, text: THINKING_TEXT, isJoined: false, emptied: 0, since: now, changesIn: null };
}

function mayStillBeShown(line, steps) {
  return line.id === null || steps.some(step => step.id === line.id
    && (lineTextOf(step) === line.text || (!hasPlainWord(step) && Boolean(step.now) === line.isJoined && (step.emptied || 0) === line.emptied)));
}

function nextStepLine(line, steps, now) {
  const step = stepGoingOn(steps);
  const next = step
    ? { id: step.id, text: lineTextOf(step), isJoined: Boolean(step.now), emptied: step.emptied || 0, since: now, changesIn: null }
    : plainStepLine(now);
  if (next.text === line.text) return { ...next, since: line.since };
  const changesIn = line.since + LABEL_STAYS_MS - now;
  return changesIn > 0 && mayStillBeShown(line, steps) ? { ...line, changesIn } : next;
}

function stepTimeText(step) {
  const wholeSeconds = Math.round(step.ms / 1000);
  return wholeSeconds ? durationText(wholeSeconds * 1000) : '';
}

function stepResultsText(step) {
  if (step.results !== undefined) return step.results === 1 ? '1 result' : `${step.results} results`;
  return step.count === undefined ? '' : `Count: ${step.count}`;
}

function stepLabelText(step) {
  return step.state !== 'failed' || SAYS_IT_FAILED.test(step.label) ? step.label : `${step.label} didn't work`;
}

function stepFactsText(step) {
  return [stepResultsText(step), step.times ? `${step.times} times` : '', stepTimeText(step)].filter(Boolean).join(' · ');
}

function isPlainRow(step) {
  return !step.pages && !step.now && !stepResultsText(step);
}

function isSameRow(above, step) {
  return isPlainRow(above) && isPlainRow(step) && above.label === step.label && above.detail === step.detail && String(above.said) === String(step.said)
    && (above.state === step.state || (above.state === 'done' && step.state === 'running'));
}

function addedTimes(above, step) {
  return above.ms === null && step.ms === null ? null : (above.ms || 0) + (step.ms || 0);
}

function stepRows(steps) {
  const rows = [];
  for (const step of steps) {
    const above = rows.at(-1);
    if (above && isSameRow(above, step)) rows[rows.length - 1] = { ...above, state: step.state, ms: addedTimes(above, step), times: (above.times || 1) + 1 };
    else rows.push(step);
  }
  return rows;
}

function folderStep(text, id, startMs) {
  const outcome = FOLDER_STEP_OUTCOME.exec(plainText(text));
  if (!outcome) return null;
  const failed = outcome[1] === 'not done';
  return { id, kind: 'computer', label: failed ? 'A step in your folder' : 'Did a step in your folder',
    state: failed ? 'failed' : 'done', start_ms: startMs, ms: 0 };
}

function createStepList({ now, earlierMs = 0 }) {
  const startedAt = now() - earlierMs;
  const elapsed = () => Math.max(0, Math.round(now() - startedAt));
  let steps = [];
  let toldMs = null;
  let toolAt = 0;
  const said = new Map();

  function say(step, words) {
    if (step && words) said.set(step.id, [...(said.get(step.id) || []), words]);
  }

  function put(step) {
    const at = steps.findIndex(held => held.id === step.id);
    if (at < 0) steps.push(step);
    else steps[at] = step;
  }

  return {
    elapsed,
    steps: () => steps,
    withWhatWasSaid: listed => listed.map(step => (said.has(step.id) ? { ...step, said: said.get(step.id) } : step)),
    ranTools: () => steps.some(step => !OWN_STEP_KINDS.has(step.kind)),
    startTool() { toolAt = steps.length; },
    endTool(reason) { say(steps[Math.min(toolAt, steps.length - 1)], reason); },
    take(event) {
      if (event.steps) {
        const whole = usableSteps(event.steps);
        steps = whole.steps;
        toldMs = whole.ms;
        return;
      }
      const step = usableStep(event.step);
      if (step && (steps.length < MOST_STEPS_SHOWN || steps.some(held => held.id === step.id))) put(step);
      toldMs = null;
    },
    takeFolderStep(text) {
      const step = steps.length < MOST_STEPS_SHOWN ? folderStep(text, steps.length + 1, elapsed()) : null;
      if (!step) return false;
      put(step);
      say(step, text.replace(FOLDER_STEP_OUTCOME, '').trim());
      return true;
    },
    record() {
      if (!steps.length) return null;
      const ms = toldMs === null ? elapsed() : toldMs;
      return { ms, steps: steps.map(step => OPEN_STEP_STATES.has(step.state)
        ? { ...withoutRunningStep(step), state: 'stopped', ms: Math.max(0, ms - step.start_ms) } : step) };
    },
  };
}

if (typeof module !== 'undefined') {
  module.exports = {
    STEP_STATE_WORDS, stepLink, usableStep, usableSteps, durationText, thoughtForText, finishedLineText, runningStepText, stepTimeText, stepFactsText, stepLabelText,
    stepRows, plainStepLine, nextStepLine, createStepList,
  };
}
