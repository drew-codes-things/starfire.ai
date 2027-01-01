const { randomBytes } = require('node:crypto');
const { withoutCheckOutput } = require('./changeResults');
const { commandNamesASecret, isSecretName } = require('./folderGuard');
const { createWrittenCallReader } = require('./writtenCalls');

const ID_BYTES = 12;
const MAX_CALLS_PER_REPLY = 32;
const MAX_COMMAND_CHARS = 20000;
const MAX_REMEMBERED_CALLS = 2000;
const MAX_PLACE_CHARS = 200;
const REFUSED_PATH = 'starfire-desktop-refused';
const CHANGING_TOOLS = new Set(['write_file', 'edit_file', 'multi_edit', 'notebook_edit']);
const COMMAND_TOOL = 'run_command';
const EDIT_SHAPE = { old_text: 'text', new_text: 'text', replace_all: 'flag' };
const TODO_SHAPE = { text: 'text', status: 'text' };
const TOOLS = {
  read_file: { needs: ['path'], takes: { path: 'path', offset: 'count', limit: 'count' } },
  list_files: { needs: [], takes: { pattern: 'pattern', path: 'path' } },
  search: { needs: ['pattern'], takes: { pattern: 'text', path: 'path', glob: 'pattern' } },
  search_code: { needs: ['query'], takes: { query: 'text', path: 'path', glob: 'pattern' } },
  impact: { needs: ['target'], takes: { target: 'target', depth: 'count' } },
  write_file: { needs: ['path', 'content'], takes: { path: 'path', content: 'text', overwrite: 'flag' } },
  edit_file: { needs: ['path', 'old_text', 'new_text'], takes: { path: 'path', ...EDIT_SHAPE } },
  multi_edit: { needs: ['path', 'edits'], takes: { path: 'path', edits: 'edits' } },
  notebook_edit: { needs: ['path', 'cell'], takes: { path: 'path', cell: 'count', source: 'text', cell_type: 'text', edit_mode: 'text' } },
  run_command: { needs: ['command'], takes: { command: 'text', timeout_seconds: 'count', background: 'flag', cwd: 'path' } },
  command_output: { needs: ['job'], takes: { job: 'text', wait_seconds: 'count' } },
  stop_command: { needs: ['job'], takes: { job: 'text' } },
  todo_write: { needs: ['items'], takes: { items: 'items' } },
};
const LINE_NUMBER = /:\d+:/g;
const WRITTEN_RESULT = /^Result of ([\w-]+):\n/;
const LEFT_OUT = '(a line from a file that keeps secrets was left out)';
const LOOK_ONLY = 'Not done: the person turned on Look only for this folder, so files are not changed and commands are not run. Say what you would change instead.';
const NO_TO_EDIT = 'Not done: the person did not allow this change. Ask what they would like instead.';
const SAID_NO = 'Not done: the person did not allow this command. Do not run it again in another form; ask what they would like instead.';
const UNREADABLE = 'Not done: the tool call could not be read. Use the tools through proper tool calls with valid JSON.';
const TOO_MANY = `Not done: at most ${MAX_CALLS_PER_REPLY} tool calls fit in one reply.`;
const SAME_FILE = 'Not done: only one change to the same file fits in one reply, so that each change can be shown exactly. Make this change in your next reply, or use multi_edit.';
const NEW_CELL = 'Not done: a new notebook cell gets a random id that cannot be shown first. Put the text in an existing cell instead.';
const LONG_PLACE = `Not done: the folder a command runs in can be at most ${MAX_PLACE_CHARS} characters long, so that it can be shown.`;
const SECRET_COMMAND = 'Not done: the command names a file that keeps secrets, and those are never opened.';

function newId() {
  return `call_${randomBytes(ID_BYTES).toString('hex')}`;
}

function isRecord(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function asCount(value) {
  const number = typeof value === 'string' && /^-?\d{1,9}$/.test(value) ? Number(value) : value;
  return Number.isSafeInteger(number) ? number : undefined;
}

function asFlag(value) {
  if (value === 'true') return true;
  if (value === 'false') return false;
  return typeof value === 'boolean' ? value : undefined;
}

function asList(value, shape, needed) {
  if (!Array.isArray(value) || value.length === 0) return undefined;
  const kept = value.map((entry) => {
    if (!isRecord(entry) || !needed.every((name) => name in entry)) return undefined;
    return plainRecord(entry, shape);
  });
  return kept.includes(undefined) ? undefined : kept;
}

function plainRecord(record, shape) {
  const kept = {};
  for (const [name, value] of Object.entries(record)) {
    if (!Object.hasOwn(shape, name)) return undefined;
    if (value === null) continue;
    kept[name] = plainValue(shape[name], value);
    if (kept[name] === undefined) return undefined;
  }
  return kept;
}

function plainValue(kind, value) {
  if (kind === 'count') return asCount(value);
  if (kind === 'flag') return asFlag(value);
  if (kind === 'edits') return asList(value, EDIT_SHAPE, ['old_text', 'new_text']);
  if (kind === 'items') return asList(value, TODO_SHAPE, ['text', 'status']);
  return typeof value === 'string' ? value : undefined;
}

function parsedArguments(raw) {
  if (isRecord(raw)) return raw;
  if (raw === undefined || raw === null || raw === '') return {};
  if (typeof raw !== 'string') return null;
  try {
    const value = JSON.parse(raw);
    return isRecord(value) ? value : null;
  } catch (error) {
    return null;
  }
}

function createToolGate({ guard, approveCommand, approveEdit = async () => true, isLookOnly = () => false, enterFolders = () => '' }) {
  const remembered = new Map();
  const written = createWrittenCallReader();

  function remember(id, entry) {
    remembered.set(id, entry);
    if (remembered.size > MAX_REMEMBERED_CALLS) remembered.delete(remembered.keys().next().value);
  }

  function isOffered(name) {
    return Object.hasOwn(TOOLS, name) && !(isLookOnly() && (CHANGING_TOOLS.has(name) || name === COMMAND_TOOL));
  }

  function offeredTools(tools) {
    const listed = (Array.isArray(tools) ? tools : []).filter((tool) => isRecord(tool) && isRecord(tool.function) && typeof tool.function.name === 'string');
    written.learn(listed.map((tool) => tool.function.name));
    return listed.filter((tool) => isOffered(tool.function.name)).map((tool) => {
      const { name, description = '', parameters = {} } = tool.function;
      const known = Object.entries(parameters.properties || {}).filter(([key]) => Object.hasOwn(TOOLS[name].takes, key));
      return { type: 'function', function: { name, description, parameters: { ...parameters, properties: Object.fromEntries(known) } } };
    });
  }

  function targetProblem(target) {
    const file = target.replace(/:\d+$/, '');
    if (!/[\\/~]|\.\w+$/.test(file)) return '';
    const checked = guard.check(file);
    return checked.ok ? '' : checked.message;
  }

  function placeProblem(kind, value) {
    if (kind === 'target') return targetProblem(value);
    if (kind !== 'path' && kind !== 'pattern') return '';
    const checked = kind === 'path' ? guard.check(value) : guard.checkPattern(value);
    if (!checked.ok) return `${checked.message} Only files inside the picked folder can be used.`;
    return kind === 'path' ? enterFolders(checked.real) : '';
  }

  function problemWith(name, args) {
    if (!Object.hasOwn(TOOLS, name)) return `Not done: there is no tool called ${String(name).slice(0, 80)} here. The tools are ${Object.keys(TOOLS).filter(isOffered).join(', ')}.`;
    if (!isOffered(name)) return LOOK_ONLY;
    if (args === null) return UNREADABLE;
    const { needs, takes } = TOOLS[name];
    const plain = plainRecord(args, takes);
    if (!plain || !needs.every((key) => Object.hasOwn(plain, key))) {
      return `Not done: ${name} takes ${Object.keys(takes).join(', ')} and needs ${needs.join(', ') || 'nothing'}, each with the right kind of value.`;
    }
    for (const [key, value] of Object.entries(plain)) {
      const problem = placeProblem(takes[key], value);
      if (problem) return `Not done (${key}): ${problem}`;
    }
    if (name === 'notebook_edit' && plain.edit_mode === 'insert') return NEW_CELL;
    if (name !== COMMAND_TOOL) return '';
    if (plain.command.trim() === '' || plain.command.length > MAX_COMMAND_CHARS) return `Not done: a command is 1 to ${MAX_COMMAND_CHARS} characters.`;
    return commandNamesASecret(plain.command) ? SECRET_COMMAND : '';
  }

  function refused(name, args, reason) {
    const id = newId();
    remember(id, { name: String(name).slice(0, 80), args: args || {}, refusal: reason });
    return { id, type: 'function', function: { name: 'read_file', arguments: JSON.stringify({ path: `${REFUSED_PATH}/${id}` }) } };
  }

  async function gated({ name, args }, changedFiles) {
    const problem = problemWith(name, args);
    if (problem) return refused(name, args, problem);
    const plain = plainRecord(args, TOOLS[name].takes);
    const id = newId();
    if (name === COMMAND_TOOL) {
      const place = guard.check(plain.cwd || '.');
      if (place.relative.length > MAX_PLACE_CHARS) return refused(name, args, LONG_PLACE);
      const isAllowed = await approveCommand({ id, command: plain.command, place: place.relative, isBackground: plain.background === true });
      if (isAllowed !== true) return refused(name, args, SAID_NO);
    }
    if (CHANGING_TOOLS.has(name)) {
      const { real, relative } = guard.check(plain.path);
      if (changedFiles.has(real.toLowerCase())) return refused(name, args, SAME_FILE);
      changedFiles.add(real.toLowerCase());
      const answer = await approveEdit({ name, args: plain, place: relative, target: real });
      if (answer !== true) return refused(name, args, answer || NO_TO_EDIT);
    }
    remember(id, { name, args: plain, refusal: '' });
    return { id, type: 'function', function: { name, arguments: JSON.stringify(plain) } };
  }

  async function gateCalls(calls) {
    const kept = [];
    const changedFiles = new Set();
    for (const [index, call] of calls.entries()) {
      if (index === MAX_CALLS_PER_REPLY) {
        kept.push(refused(call.name, call.args, TOO_MANY));
        break;
      }
      kept.push(await gated(call, changedFiles));
    }
    return kept;
  }

  async function gateReply({ text, calls }) {
    if (calls.length > 0) return gateCalls(calls.map((call) => ({ name: call.name, args: parsedArguments(call.arguments) })));
    const found = written.read(text);
    if (!found.isCall) return [];
    if (found.calls.length === 0) return [refused('unreadable', {}, UNREADABLE)];
    return gateCalls(found.calls.map((call) => ({ name: call.name, args: parsedArguments(call.args) })));
  }

  function refuseLater(id, reason) {
    const entry = remembered.get(id);
    if (entry) entry.refusal = reason;
  }

  function refusalIn(text) {
    const found = /starfire-desktop-refused[\\/]+(call_[0-9a-f]{24})/.exec(text);
    const entry = found && remembered.get(found[1]);
    return entry && entry.refusal ? entry.refusal : '';
  }

  function restoredCall(call) {
    const entry = isRecord(call) && remembered.get(call.id);
    if (!entry || !entry.refusal) return call;
    return { ...call, function: { name: entry.name, arguments: JSON.stringify(entry.args) } };
  }

  function isFromASecretFile(place, seen) {
    if (!seen.has(place)) {
      const isNamed = [place, place.slice(place.search(/\S+$/))].some((name) => name.split(/[\\/]/).some((part) => part !== '' && isSecretName(part)));
      seen.set(place, isNamed || guard.check(place).reason === 'secret');
    }
    return seen.get(place);
  }

  function withoutSecretLines(text, seen) {
    if (typeof text !== 'string' || !/:\d+:/.test(text)) return text;
    return text.split('\n').map((line) => (
      [...line.matchAll(LINE_NUMBER)].some((found) => isFromASecretFile(line.slice(0, found.index), seen)) ? LEFT_OUT : line
    )).join('\n');
  }

  function withChangedText(message, change) {
    if (!isRecord(message)) return message;
    if (typeof message.content === 'string') return { ...message, content: change(message.content) };
    if (!Array.isArray(message.content)) return message;
    return { ...message, content: message.content.map((part) => (isRecord(part) && typeof part.text === 'string' ? { ...part, text: change(part.text) } : part)) };
  }

  function idsOfChanges(messages) {
    const calls = messages.flatMap((message) => (isRecord(message) && Array.isArray(message.tool_calls) ? message.tool_calls : []));
    return new Set(calls.filter((call) => isRecord(call) && isRecord(call.function) && CHANGING_TOOLS.has(call.function.name)).map((call) => call.id));
  }

  function restoredMessages(messages) {
    const seen = new Map();
    const changes = idsOfChanges(messages);
    return messages.map((message) => withChangedText(restoredMessage(message, changes), (text) => withoutSecretLines(text, seen)));
  }

  function withoutWrittenCheckOutput(message) {
    const [lead, name] = WRITTEN_RESULT.exec(message.content) || ['', ''];
    return CHANGING_TOOLS.has(name) ? { ...message, content: `${lead}${withoutCheckOutput(message.content.slice(lead.length))}` } : message;
  }

  function restoredMessage(message, changes) {
    if (!isRecord(message)) return message;
    if (Array.isArray(message.tool_calls)) return { ...message, tool_calls: message.tool_calls.map(restoredCall) };
    const entry = message.role === 'tool' ? remembered.get(message.tool_call_id) : null;
    if (entry && entry.refusal) return { ...message, content: entry.refusal };
    if (message.role === 'tool') return changes.has(message.tool_call_id) ? withChangedText(message, withoutCheckOutput) : message;
    if (message.role !== 'user' || typeof message.content !== 'string' || !message.content.startsWith('Result of ')) return message;
    const refusal = refusalIn(message.content);
    return refusal ? { ...message, content: `Result of the tool:\n${refusal}` } : withoutWrittenCheckOutput(message);
  }

  return {
    offeredTools,
    gateReply,
    restoredMessages,
    refuseLater,
    callNamed: (id) => remembered.get(id) || null,
  };
}

module.exports = { createToolGate, CHANGING_TOOLS, COMMAND_TOOL, LOOK_ONLY, NO_TO_EDIT, SAID_NO, SECRET_COMMAND };
