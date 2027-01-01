'use strict';

const SESSION_ID = /^[0-9a-f]{16}$/;
const UNNAMED_COMPUTER = 'A computer';
const DEFAULT_MODE = 'default';
const ON_THE_COMPUTER = 'On the computer';
const THE_COMPUTER = 'the computer';
const SESSION_ENDED = 'The session ended on the computer.';
const SHARED_FROM_HERE = 'Sharing started here. Everything above is the earlier conversation.';
const MISSED_NOTE = 'Some older lines were dropped.';
const BREAKS_THE_STEPS = new Set([SESSION_ENDED, SHARED_FROM_HERE, MISSED_NOTE]);
const COMPACTED_LINE = 'Conversation compacted: Arty carries on from this summary';
const NO_SUMMARY_SHOWN = 'No summary was kept.';
const MAX_KEPT_ITEMS = 2000;
const FINISHED_AFTER_MS = 4000;
const MAX_REMEMBERED_QUESTIONS = 100;
const NEAR_BOTTOM_PX = 48;
const COMPOSER_MAX_PX = 200;
const MAX_TARGET_CHARS = 80;
const FAILED_RESULT = /^(Error|Not done)/;
const STEP_TARGETS = ['path', 'pattern', 'command', 'url', 'query', 'task', 'job', 'name'];
const MCP_TOOL = /^mcp__(.+?)__(.+)$/;
const SHELL_TOKEN = /(\s+)(#[^\n]*)?|("(?:[^"\\]|\\[\s\S])*"?|'[^']*'?)|(\$\{[^}\n]*\}?|\$\w+|\$[@*#?!$-])|([^\s"'$;|&()<>`\\]+|\\[\s\S]?)|[\s\S]/g;
const SHELL_SETTING = /^[A-Za-z_]\w*\+?=/;
const BEFORE_A_COMMAND = new Set(['if', 'then', 'elif', 'else', 'while', 'until', 'do', 'time', 'exec', 'sudo', 'env', '!', '{']);
const STARTS_A_COMMAND = new Set(['$', ';', '|', '&', '(', '`']);
const MAX_COLOURED_CHARS = 8000;
const MAX_LINES_AT_FIRST = 9;
const WEB_ADDRESS = /^https?:[/][/]/i;
const TRAILING_PUNCTUATION = /[.,;:!?)]+$/;
const FENCE = /^\s*```/;
const HEADING = /^\s*#{1,6}\s+(.*)$/;
const QUOTE = /^\s*>\s?(.*)$/;
const BULLET = /^\s*[-*•]\s+(.*)$/;
const NUMBERED = /^\s*\d+[.)]\s+(.*)$/;
const INLINE = /`([^`]+)`|\*\*([^*]+)\*\*|\[([^\]]+)\]\(([^)\s]+)\)|(https?:[/][/][^\s<>"'`]+)|(^|[^\w*])\*([^*\s](?:[^*]*[^*\s])?)\*(?![\w*])/g;
const MOVES_ACTIVITY = new Set(['user', 'remote_message', 'assistant', 'tool_call', 'tool_result', 'permission', 'permission_answered', 'error', 'end']);

function computerName(session) {
  return String(session?.name || UNNAMED_COMPUTER);
}

function sessionTitle(session) {
  return String(session?.title || computerName(session));
}

function sessionDetails(session) {
  const parts = [];
  if (session?.title && session?.name) parts.push(String(session.name));
  if (session?.folder && !sessionTitle(session).startsWith(String(session.folder))) parts.push(String(session.folder));
  if (session?.model) parts.push(String(session.model));
  parts.push(`${session?.mode || DEFAULT_MODE} mode`);
  return parts.join(' · ');
}

function sessionLine(session) {
  return `${sessionTitle(session)} · ${sessionDetails(session)}`;
}

function fileAction(done, doing) {
  return {
    group: done,
    files: true,
    one: (target) => `${done} ${target || 'a file'}`,
    many: (count) => `${done} ${count} files`,
    doing: (target) => `${doing} ${target || 'a file'}`,
  };
}

function plainAction(one, many, doing) {
  return { one: () => one, many, doing: (target) => (target ? `${doing} ${target}` : doing) };
}

const TOOL_ACTIONS = {
  read_file: fileAction('Read', 'Reading'),
  write_file: fileAction('Wrote', 'Writing'),
  edit_file: fileAction('Edited', 'Editing'),
  multi_edit: fileAction('Edited', 'Editing'),
  notebook_edit: fileAction('Edited', 'Editing'),
  run_command: plainAction('Ran a command', (count) => `Ran ${count} commands`, 'Running'),
  command_output: plainAction('Checked a running command', (count) => `Checked running commands ${count} times`, 'Reading the output of job'),
  stop_command: plainAction('Stopped a command', (count) => `Stopped ${count} commands`, 'Stopping job'),
  list_files: plainAction('Listed files', (count) => `Listed files ${count} times`, 'Listing'),
  search: plainAction('Searched the project', (count) => `Searched the project ${count} times`, 'Searching for'),
  web_fetch: plainAction('Fetched a web page', (count) => `Fetched ${count} web pages`, 'Fetching'),
  web_search: plainAction('Searched the web', (count) => `Searched the web ${count} times`, 'Searching the web for'),
  todo_write: plainAction('Updated the to-do list', () => 'Updated the to-do list', 'Updating the to-do list'),
  explore: plainAction('Explored the project', (count) => `Explored the project ${count} times`, 'Exploring:'),
  helper: plainAction('Asked a helper', (count) => `Asked helpers ${count} times`, 'Handing work to'),
  skill: plainAction('Loaded a skill', (count) => `Loaded ${count} skills`, 'Loading the skill'),
  present_plan: plainAction('Shared a plan', (count) => `Shared ${count} plans`, 'Writing up a plan'),
};

function unknownAction(tool) {
  const mcp = tool.match(MCP_TOOL);
  const label = mcp ? `${mcp[2]} from ${mcp[1]}` : tool || 'a tool';
  return { one: () => `Used ${label}`, many: (count) => `Used ${label} ${count} times`, doing: () => `Using ${label}` };
}

function actionOf(tool) {
  return Object.hasOwn(TOOL_ACTIONS, tool) ? TOOL_ACTIONS[tool] : unknownAction(tool);
}

function oneLine(text) {
  const flat = String(text).replace(/\s+/g, ' ').trim();
  return flat.length > MAX_TARGET_CHARS ? `${flat.slice(0, MAX_TARGET_CHARS - 3)}...` : flat;
}

function fileName(path) {
  return String(path ?? '').split(/[\\/]/).filter(Boolean).at(-1) ?? '';
}

function parsedInput(text) {
  try {
    const value = JSON.parse(text);
    return value && typeof value === 'object' && !Array.isArray(value) ? value : null;
  } catch {
    return null;
  }
}

function targetOf(tool, args) {
  if (!args) return '';
  if (actionOf(tool).files) return fileName(args.path);
  const key = STEP_TARGETS.find((name) => typeof args[name] === 'string' && args[name].trim());
  return key ? oneLine(args[key]) : '';
}

function newStep(tool, input, startedAt = null) {
  const args = parsedInput(input);
  return { tool, input, args, shownInput: readableInput({ tool, input, args }), target: targetOf(tool, args), output: null, failed: false, startedAt, ms: null, answer: null };
}

function lowerFirst(text) {
  return text.charAt(0).toLowerCase() + text.slice(1);
}

function toolSummary(steps) {
  const groups = new Map();
  for (const step of steps) {
    const action = actionOf(step.tool);
    const key = action.group ?? step.tool;
    if (!groups.has(key)) groups.set(key, { action, targets: new Set(), count: 0 });
    const group = groups.get(key);
    group.count += 1;
    group.targets.add(step.target);
  }
  return [...groups.values()].map(({ action, targets, count }) => {
    const total = action.files ? targets.size : count;
    return total === 1 ? action.one([...targets][0]) : action.many(total);
  }).map((phrase, index) => (index ? lowerFirst(phrase) : phrase)).join(', ');
}

function stepLine(step) {
  const action = actionOf(step.tool);
  if (action.files || !step.target) return action.one(step.target);
  return `${action.one(step.target)}: ${step.target}`;
}

function failedLine(step) {
  return `${actionOf(step.tool).doing(step.target)} didn't work`;
}

function blockSummary(steps) {
  const worked = toolSummary(steps.filter((step) => !step.failed));
  const failed = [...new Set(steps.filter((step) => step.failed).map(failedLine))];
  return [worked, ...failed].filter(Boolean).map((phrase, index) => (index ? lowerFirst(phrase) : phrase)).join(', ');
}

function secondsText(ms) {
  const seconds = Math.floor((ms ?? 0) / 1000);
  if (!seconds) return '';
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}

function runningGroup(transcript) {
  return workingGroups(transcript).find((group) => group.steps.some((step) => isOpenIn(transcript.answer, step))) ?? null;
}

function runningStep(transcript) {
  return runningGroup(transcript)?.steps.findLast((step) => isOpenIn(transcript.answer, step)) ?? null;
}

function runningLine(step) {
  return actionOf(step.tool).doing(step.target);
}

function runningMs(step, now) {
  return step.startedAt === null ? null : Math.max(0, now - step.startedAt);
}

function stepRow(step, isLive) {
  const isRunning = isLive && step.output === null;
  const input = step.shownInput;
  const settled = step.failed ? failedLine(step) : stepLine(step);
  return { step, isRunning, failed: step.failed, label: isRunning ? runningLine(step) : settled, times: 1, ms: step.ms, input, isOpenable: Boolean(input || step.output) };
}

function isSameStepRow(above, row) {
  return !above.isOpenable && !row.isOpenable && !row.isRunning && above.failed === row.failed && above.label === row.label;
}

function rowFacts(row) {
  return [row.times > 1 ? `${row.times} times` : '', secondsText(row.ms)].filter(Boolean).join(' · ');
}

function blockRows(steps, isLive) {
  const rows = [];
  const newestAnswer = steps.at(-1)?.answer;
  for (const step of steps) {
    const row = stepRow(step, isLive && step.answer === newestAnswer);
    const above = rows.at(-1);
    if (above && isSameStepRow(above, row)) {
      above.ms = (above.ms ?? 0) + (row.ms ?? 0);
      above.times += 1;
    } else rows.push(row);
  }
  return rows;
}

function wordTone(word, isCommand) {
  if (isCommand) return SHELL_SETTING.test(word) ? '' : 'command';
  return word.startsWith('-') ? 'quiet' : '';
}

function shellSpans(text) {
  const coloured = text.slice(0, MAX_COLOURED_CHARS);
  const spans = [];
  const add = (tone, part) => {
    if (!part) return;
    if (spans.at(-1)?.tone === tone) spans.at(-1).text += part;
    else spans.push({ tone, text: part });
  };
  let isCommand = true;
  let startsWord = true;
  for (const [whole, space, comment, quoted, variable, word] of coloured.matchAll(SHELL_TOKEN)) {
    if (space) {
      add('', space);
      add('quiet', comment);
      isCommand ||= whole.includes('\n');
    } else if (quoted || variable) {
      add(quoted ? 'string' : 'variable', whole);
      if (startsWord) isCommand = false;
    } else if (word) {
      const tone = startsWord ? wordTone(word, isCommand) : '';
      add(tone, word);
      if (tone === 'command') isCommand = BEFORE_A_COMMAND.has(word);
    } else {
      add(whole === '$' ? 'quiet' : '', whole);
      isCommand ||= STARTS_A_COMMAND.has(whole);
    }
    startsWord = Boolean(space) || !(quoted || variable || word);
  }
  add('', text.slice(MAX_COLOURED_CHARS));
  return spans;
}

function firstLines(text) {
  const lines = text.split('\n');
  return lines.length > MAX_LINES_AT_FIRST ? { text: lines.slice(0, MAX_LINES_AT_FIRST).join('\n'), total: lines.length } : { text, total: 0 };
}

function changeLines(before, after) {
  const marked = (text, mark) => (typeof text === 'string' && text ? text.split('\n').map((line) => `${mark} ${line}`) : []);
  return [...marked(before, '-'), ...marked(after, '+')].join('\n');
}

function shownValue(value) {
  if (typeof value === 'string') return value;
  if (Array.isArray(value)) return value.map((entry) => (entry && typeof entry === 'object' ? Object.values(entry).join(' ') : String(entry))).join(', ');
  return JSON.stringify(value);
}

function readableInput(step) {
  const { args } = step;
  if (!args) return step.input;
  if (typeof args.command === 'string' && step.tool === 'run_command') return `$ ${args.command}`;
  const path = typeof args.path === 'string' ? [`path: ${args.path}`] : [];
  if (typeof args.old_text === 'string' || typeof args.new_text === 'string') return [...path, changeLines(args.old_text, args.new_text)].join('\n');
  if (Array.isArray(args.edits)) return [...path, ...args.edits.map((edit) => changeLines(edit?.old_text, edit?.new_text))].join('\n');
  if (typeof args.content === 'string') return [...path, args.content].join('\n');
  return Object.entries(args).map(([key, value]) => `${key}: ${shownValue(value)}`).join('\n');
}

function diffTone(line) {
  if (line.startsWith('+++') || line.startsWith('---')) return '';
  if (line.startsWith('+')) return 'added';
  if (line.startsWith('-')) return 'removed';
  return line.startsWith('@@') ? 'marker' : '';
}

function newTranscript() {
  return { items: [], questions: new Map(), last: null, nextId: 1, inHistory: false, answer: 1, hasResult: false };
}

function addedSince(transcript, firstNewId) {
  const start = transcript.items.findLastIndex((item) => item.id < firstNewId) + 1;
  return transcript.items.slice(start);
}

function markSharingStart(transcript, event) {
  if (event?.history) transcript.inHistory = true;
  else if (transcript.inHistory) {
    transcript.inHistory = false;
    addNote(transcript, SHARED_FROM_HERE);
  }
}

function pushed(transcript, fields) {
  const item = { id: transcript.nextId, ...fields };
  transcript.nextId += 1;
  transcript.items.push(item);
  return { item, isNew: true };
}

function addNote(transcript, text, problem = false) {
  return pushed(transcript, { kind: 'note', text, problem }).item;
}

function lastItem(transcript, kind) {
  const item = transcript.items.at(-1);
  return item?.kind === kind ? item : null;
}

function isOpenStep(step) {
  return step.output === null;
}

function isOpenIn(answer, step) {
  return isOpenStep(step) && step.answer === answer;
}

function endsTheSteps(item) {
  if (item.kind === 'note') return item.problem || BREAKS_THE_STEPS.has(item.text);
  return item.kind !== 'tools';
}

function workingGroups(transcript) {
  const start = transcript.items.findLastIndex(endsTheSteps) + 1;
  return transcript.items.slice(start).filter((item) => item.kind === 'tools').reverse();
}

function beginAnswerAfterResults(transcript) {
  if (transcript.hasResult) transcript.answer += 1;
  transcript.hasResult = false;
}

function addStep(transcript, step) {
  step.answer = transcript.answer;
  const group = lastItem(transcript, 'tools');
  if (!group) return pushed(transcript, { kind: 'tools', steps: [step] });
  group.steps.push(step);
  return { item: group, isNew: false };
}

function addResult(transcript, tool, text, now) {
  const isAskedFor = (candidate) => isOpenIn(transcript.answer, candidate) && candidate.tool === tool;
  const group = workingGroups(transcript).findLast((candidate) => candidate.steps.some(isAskedFor));
  const change = group ? { item: group, isNew: false } : addStep(transcript, newStep(tool, ''));
  const step = group ? group.steps.find(isAskedFor) : change.item.steps.at(-1);
  transcript.hasResult = true;
  step.output = text;
  step.failed = FAILED_RESULT.test(text);
  step.ms = now === null ? null : runningMs(step, now);
  return change;
}

function rememberQuestion(transcript, requestId, text) {
  transcript.questions.delete(requestId);
  transcript.questions.set(requestId, String(text).split('\n')[0]);
  while (transcript.questions.size > MAX_REMEMBERED_QUESTIONS) transcript.questions.delete(transcript.questions.keys().next().value);
}

function answeredLine(event, question) {
  const by = String(event?.by || THE_COMPUTER);
  const who = by === THE_COMPUTER ? 'on the computer' : `by ${by}`;
  return `${event?.allow ? 'Allowed' : 'Denied'} ${who}${question ? `: ${question}` : ''}`;
}

function eventChange(transcript, event, now) {
  const text = String(event?.text ?? '');
  const tool = String(event?.tool ?? '');
  switch (event?.type) {
    case 'user': return pushed(transcript, { kind: 'user', who: ON_THE_COMPUTER, text });
    case 'remote_message': return pushed(transcript, { kind: 'user', who: String(event.by || 'Someone'), text });
    case 'assistant': {
      const reply = lastItem(transcript, 'assistant');
      if (!reply) return pushed(transcript, { kind: 'assistant', text });
      reply.text += text;
      return { item: reply, isNew: false };
    }
    case 'tool_call':
      beginAnswerAfterResults(transcript);
      return addStep(transcript, newStep(tool, text, now));
    case 'tool_result': return addResult(transcript, tool, text, now);
    case 'permission':
      if (event.request_id) rememberQuestion(transcript, String(event.request_id), text);
      return null;
    case 'permission_answered':
      return pushed(transcript, { kind: 'note', text: answeredLine(event, transcript.questions.get(String(event.request_id))), problem: false });
    case 'compacted': return pushed(transcript, { kind: 'compacted', text });
    case 'status': return text ? pushed(transcript, { kind: 'note', text, problem: false }) : null;
    case 'error': return pushed(transcript, { kind: 'note', text: text || 'Something went wrong on the computer.', problem: true });
    case 'end': return pushed(transcript, { kind: 'note', text: SESSION_ENDED, problem: false });
    default: return null;
  }
}

function addEvent(transcript, event, now = null) {
  markSharingStart(transcript, event);
  const change = eventChange(transcript, event, event?.history ? null : now);
  if (MOVES_ACTIVITY.has(event?.type) && !event.history) {
    transcript.last = { type: event.type, step: event.type === 'tool_call' ? change.item.steps.at(-1) : null };
  }
  return change;
}

function trimTranscript(transcript, keep = MAX_KEPT_ITEMS) {
  const extra = Math.max(transcript.items.length - keep, 0);
  transcript.items.splice(0, extra);
  return extra;
}

function activityOf(transcript, { ended = false, waiting = 0, quietMs = 0 } = {}) {
  if (ended || transcript.last?.type === 'end') return { phase: 'ended', text: 'This session has ended' };
  if (waiting === 1) return { phase: 'waiting', text: 'Waiting for you to allow or deny a step' };
  if (waiting > 1) return { phase: 'waiting', text: `Waiting for you: ${waiting} requests to allow or deny` };
  const last = transcript.last;
  if (!last) return { phase: 'idle', text: 'Waiting for a message' };
  if (last.type === 'tool_call') return { phase: 'working', text: actionOf(last.step.tool).doing(last.step.target) };
  if (last.type === 'error') return { phase: 'finished', text: 'Stopped. Your turn.' };
  if (last.type !== 'assistant') return { phase: 'working', text: 'Thinking' };
  return quietMs >= FINISHED_AFTER_MS ? { phase: 'finished', text: 'Finished. Your turn.' } : { phase: 'working', text: 'Writing a reply' };
}

function isNearBottom(metrics) {
  const { scrollTop, scrollHeight, clientHeight } = metrics ?? {};
  if (![scrollTop, scrollHeight, clientHeight].every(Number.isFinite)) return true;
  return scrollHeight - scrollTop - clientHeight <= NEAR_BOTTOM_PX;
}

function inlineSpans(text) {
  const spans = [];
  const addText = (value) => {
    if (!value) return;
    const previous = spans.at(-1);
    if (previous?.type === 'text') previous.text += value;
    else spans.push({ type: 'text', text: value });
  };
  let last = 0;
  for (const match of text.matchAll(INLINE)) {
    const [whole, code, strong, label, href, bare, before, em] = match;
    addText(text.slice(last, match.index));
    last = match.index + whole.length;
    if (code !== undefined) spans.push({ type: 'code', text: code });
    else if (strong !== undefined) spans.push({ type: 'strong', text: strong });
    else if (label !== undefined && WEB_ADDRESS.test(href)) spans.push({ type: 'link', text: label, href });
    else if (label !== undefined) addText(whole);
    else if (bare !== undefined) {
      const trailing = bare.match(TRAILING_PUNCTUATION)?.[0] ?? '';
      const address = bare.slice(0, bare.length - trailing.length);
      spans.push({ type: 'link', text: address, href: address });
      addText(trailing);
    } else {
      addText(before);
      spans.push({ type: 'em', text: em });
    }
  }
  addText(text.slice(last));
  return spans;
}

function startsBlock(line) {
  return FENCE.test(line) || HEADING.test(line) || QUOTE.test(line) || BULLET.test(line) || NUMBERED.test(line);
}

function groupedLines(lines, start, pattern) {
  const found = [];
  let next = start;
  while (next < lines.length && pattern.test(lines[next])) found.push(inlineSpans(lines[next++].match(pattern)[1]));
  return { found, next };
}

function markdownBlocks(markdown) {
  const lines = String(markdown ?? '').split(/\r?\n/);
  const blocks = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    if (FENCE.test(line)) {
      const code = [];
      index += 1;
      while (index < lines.length && !FENCE.test(lines[index])) code.push(lines[index++]);
      index += 1;
      blocks.push({ type: 'code', text: code.join('\n') });
      continue;
    }
    const heading = line.match(HEADING);
    if (heading) {
      blocks.push({ type: 'heading', spans: inlineSpans(heading[1]) });
      index += 1;
      continue;
    }
    const list = [[QUOTE, null], [BULLET, false], [NUMBERED, true]].find(([pattern]) => pattern.test(line));
    if (list) {
      const { found, next } = groupedLines(lines, index, list[0]);
      blocks.push(list[1] === null ? { type: 'quote', lines: found } : { type: 'list', ordered: list[1], items: found });
      index = next;
      continue;
    }
    if (!line.trim()) {
      index += 1;
      continue;
    }
    const paragraph = [];
    while (index < lines.length && lines[index].trim() && !startsBlock(lines[index])) paragraph.push(inlineSpans(lines[index++]));
    blocks.push({ type: 'paragraph', lines: paragraph });
  }
  return blocks;
}

function permissionText(request) {
  const tool = request?.tool ? String(request.tool) : '';
  if (!tool) return 'Arty wants to use a tool';
  const detail = request?.text ? `: ${request.text}` : '';
  return `Arty wants to use ${tool}${detail}`;
}

function permissionPrompt(request) {
  const [question, ...rest] = String(request?.text ?? '').split('\n');
  const heading = !request?.tool && question ? question : permissionText({ tool: request?.tool, text: question });
  return { heading, preview: rest.join('\n').trim() };
}

function openRequests(waiting, events) {
  const open = new Map((waiting || []).map((request) => [request.request_id, request]));
  for (const event of events || []) {
    if (event.type === 'permission' && event.request_id) open.set(event.request_id, event);
    if (event.type === 'permission_answered') open.delete(event.request_id);
  }
  return [...open.values()];
}

function askedAgain(events, answered) {
  return (events || [])
    .filter((event) => event.type === 'permission' && answered.has(event.request_id) && event.seq > answered.get(event.request_id))
    .map((event) => event.request_id);
}

const FIRST_POLL = Object.freeze({ after: 0, wait: 0 });

function nextPoll(previous, read, waitSeconds) {
  return { after: Number(read?.next) || previous.after, wait: waitSeconds };
}

function isSessionId(value) {
  return SESSION_ID.test(String(value ?? ''));
}

function composerHeight(scrollHeight, most = COMPOSER_MAX_PX) {
  return Math.min(scrollHeight, most);
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    MAX_KEPT_ITEMS, FINISHED_AFTER_MS, SHARED_FROM_HERE, COMPACTED_LINE, NO_SUMMARY_SHOWN, computerName, sessionTitle,
    sessionDetails, sessionLine, addedSince, toolSummary, blockSummary, blockRows, rowFacts, MISSED_NOTE, secondsText, runningGroup, runningStep, runningLine, runningMs, shellSpans, firstLines, stepLine, readableInput, diffTone,
    newTranscript, addNote, addEvent, trimTranscript, activityOf, isNearBottom, markdownBlocks, permissionText, permissionPrompt,
    openRequests, askedAgain, FIRST_POLL, nextPoll, isSessionId, COMPOSER_MAX_PX, composerHeight,
  };
}
