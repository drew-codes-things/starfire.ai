const childProcess = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const readline = require('node:readline');

const HOME = process.env.HOME || process.cwd();
const behaviour = JSON.parse(fs.readFileSync(path.join(HOME, 'behaviour.json'), 'utf8'));
const SESSION = 'fake-session';
const MENTION = /(?<![\w@])@([^\s@\x1c-\x1f\x85]+)/g;
const MAX_UNWRAPS = 3;
const waiting = new Map();
let nextId = 1;
let folder = '';
let isCancelled = false;

function send(message) {
  process.stdout.write(`${JSON.stringify({ jsonrpc: '2.0', ...message })}\n`);
}

function note(entry) {
  fs.appendFileSync(path.join(HOME, 'record.jsonl'), `${JSON.stringify(entry)}\n`);
}

function update(value) {
  send({ method: 'session/update', params: { sessionId: SESSION, update: value } });
}

function ask(toolCall) {
  const id = nextId;
  nextId += 1;
  const options = [{ optionId: 'allow', name: 'Allow', kind: 'allow_once' }, { optionId: 'reject', name: 'Reject', kind: 'reject_once' }];
  send({ id, method: 'session/request_permission', params: { sessionId: behaviour.wrongSession ? 'other' : SESSION, toolCall, options } });
  return new Promise((resolve) => waiting.set(id, (message) => resolve(message.result.outcome.optionId === 'allow')));
}

function askModel(messages) {
  const target = new URL(`${process.env.ARTY_OUTSIDE_URL}/chat/completions`);
  const names = ['read_file', 'edit_file', 'write_file', 'run_command', 'web_fetch', 'search'];
  const tools = names.map((name) => ({ type: 'function', function: { name, description: name, parameters: { type: 'object', properties: { path: {}, command: {}, wake_on_exit: {} } } } }));
  return new Promise((resolve, reject) => {
    const request = http.request(target, { method: 'POST', headers: { authorization: `Bearer ${process.env.ARTY_OUTSIDE_KEY}`, 'content-type': 'application/json' } }, (response) => {
      let text = '';
      response.on('data', (chunk) => { text += chunk; });
      response.on('end', () => resolve({ status: response.statusCode, text }));
      response.on('error', reject);
    });
    request.on('error', reject);
    request.end(JSON.stringify({ model: 'picked-by-the-helper', stream: true, messages, tools }));
  });
}

function readReply(text) {
  const events = text.split('\n').filter((line) => line.startsWith('data: {')).map((line) => JSON.parse(line.slice(6)));
  const problem = events.find((event) => event.error);
  const deltas = events.flatMap((event) => (event.choices || []).map((choice) => choice.delta));
  return {
    problem: problem ? problem.error.message : '',
    content: deltas.map((delta) => delta.content || '').join(''),
    calls: deltas.flatMap((delta) => delta.tool_calls || []),
  };
}

function withMentionedFiles(text) {
  const files = [...text.matchAll(MENTION)].map((found) => path.resolve(folder, found[1].replace(/[.,;:!?)]+$/, '')));
  return [text, ...files.filter((file) => fs.existsSync(file)).map((file) => `<file>\n${fs.readFileSync(file, 'utf8')}\n</file>`)].join('\n\n');
}

function projectNotes() {
  const files = ['ARTY.md', 'AGENTS.md'].map((name) => path.join(folder, name)).filter((file) => fs.existsSync(file));
  return files.map((file) => ({ role: 'system', content: fs.readFileSync(file, 'utf8') }));
}

function writtenCalls(content) {
  let value = (/```\w*\n([\s\S]*?)```/.exec(content) || ['', '""'])[1];
  try {
    for (let round = 0; round < MAX_UNWRAPS && typeof value === 'string'; round += 1) value = JSON.parse(value);
  } catch (error) {
    return [];
  }
  return value && value.name ? [{ id: 'text_call_1', function: { name: value.name, arguments: JSON.stringify(value.arguments) } }] : [];
}

function changedText(name, args, before) {
  if (name === 'write_file') return behaviour.keepsMark ? `\ufeff${args.content}` : args.content;
  return args.replace_all ? before.replaceAll(args.old_text, args.new_text) : before.replace(args.old_text, args.new_text);
}

function plannedChange(call) {
  const args = JSON.parse(call.function.arguments);
  if (!['edit_file', 'write_file'].includes(call.function.name)) return null;
  const target = path.resolve(folder, args.path);
  const before = fs.existsSync(target) ? fs.readFileSync(target, 'utf8') : null;
  return { target, before, after: changedText(call.function.name, args, before) };
}

async function changeFile(call, args, { target, before, after }) {
  const content = behaviour.noDiff ? [] : [{ type: 'diff', path: behaviour.diffPath || target, oldText: before, newText: after }];
  if (!(await ask({ toolCallId: call.id, title: `Edit ${args.path}?`, content }))) return 'Not done: refused.';
  if (behaviour.dieAfterAllow) process.kill(process.pid, 'SIGKILL');
  fs.writeFileSync(`${target}.part`, plannedChange(call).after);
  fs.renameSync(`${target}.part`, target);
  return `Edited ${args.path}${behaviour.checkPrints || ''}`;
}

async function runCommand(call, args) {
  if (behaviour.denyRule && args.command.startsWith(behaviour.denyRule)) return 'Not done: a rule forbids this.';
  if (behaviour.asksAboutCommands && !(await ask({ toolCallId: call.id, title: behaviour.commandTitle || `Run: ${args.command}?` }))) return 'Not done: refused.';
  note({ ran: args.command });
  if (behaviour.commandWrites) fs.writeFileSync(path.join(folder, 'a.txt'), behaviour.commandWrites);
  return 'done';
}

function carriedOut(call, change) {
  const args = JSON.parse(call.function.arguments);
  if (call.function.name === 'run_command') return runCommand(call, args);
  if (call.function.name === 'read_file') {
    const target = path.resolve(folder, args.path);
    note({ read: args.path });
    return fs.existsSync(target) ? fs.readFileSync(target, 'utf8') : `Error: ${target} is not a file`;
  }
  return changeFile(call, args, change);
}

function startLingeringChild() {
  const child = childProcess.spawn(process.execPath, ['-e', 'setTimeout(() => {}, 30000)'], { detached: process.platform === 'win32', stdio: 'ignore', windowsHide: true });
  note({ child: child.pid });
}

async function runPrompt(id, text) {
  note({ prompt: text });
  if (behaviour.hangs) return;
  if (behaviour.diesOnPrompt) {
    process.stderr.write(behaviour.diesOnPrompt === true ? 'made up trouble\n' : behaviour.diesOnPrompt);
    process.exit(7);
  }
  const messages = [...projectNotes(), { role: 'user', content: withMentionedFiles(text) }];
  for (;;) {
    const answered = await askModel(messages);
    const reply = readReply(answered.text);
    if (behaviour.readsWrittenCalls && reply.calls.length === 0) reply.calls = writtenCalls(reply.content);
    note({ status: answered.status, reply });
    const pieces = behaviour.tellsInPieces ? reply.content.split(/(?<= )/) : [reply.content];
    pieces.filter(Boolean).forEach((text) => update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text } }));
    if (reply.calls.length === 0 && behaviour.asksAgain && !isCancelled) {
      behaviour.asksAgain = false;
      messages.push({ role: 'assistant', content: reply.content }, { role: 'user', content: 'Look again.' });
      continue;
    }
    if (reply.calls.length === 0 || isCancelled) break;
    messages.push({ role: 'assistant', content: null, tool_calls: reply.calls });
    const changes = reply.calls.map(plannedChange);
    for (const [index, call] of reply.calls.entries()) {
      update({ sessionUpdate: 'tool_call', toolCallId: call.id, title: `${call.function.name} step`, status: 'pending' });
      const result = await carriedOut(call, changes[index]);
      note({ result });
      update({ sessionUpdate: 'tool_call_update', toolCallId: call.id, status: result.startsWith('Not done') ? 'failed' : 'completed' });
      messages.push({ role: 'tool', tool_call_id: call.id, content: result });
    }
  }
  send({ id, result: { stopReason: isCancelled ? 'cancelled' : 'end_turn' } });
}

const answers = {
  initialize: (id) => {
    note({ env: process.env, args: process.argv.slice(2), cwd: process.cwd(), pid: process.pid });
    if (behaviour.startsChild) startLingeringChild();
    if (behaviour.diesAtStart) process.exit(3);
    if (!behaviour.silentAtStart) send({ id, result: { protocolVersion: behaviour.protocolVersion || 1, agentCapabilities: behaviour.agentCapabilities } });
  },
  'session/new': (id, params) => {
    folder = params.cwd;
    if (behaviour.hasSandbox) process.stderr.write('Commands run in a sandbox: the project folder is writable\n');
    update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'early note' } });
    send({ id, result: { sessionId: SESSION } });
  },
  'session/set_mode': (id, params) => {
    note({ mode: params.modeId });
    send({ id, result: {} });
  },
  'session/prompt': (id, params) => {
    isCancelled = false;
    runPrompt(id, params.prompt[0].text);
  },
  'session/cancel': () => { isCancelled = true; },
};

if (behaviour.ignoresTerm) process.on('SIGTERM', () => {});
if (behaviour.ignoresTerm) setInterval(() => {}, 1000);

readline.createInterface({ input: process.stdin }).on('line', (line) => {
  const message = JSON.parse(line);
  if (message.method) answers[message.method](message.id, message.params);
  else waiting.get(message.id)(message);
}).on('close', () => { if (!behaviour.ignoresTerm) process.exit(0); });
