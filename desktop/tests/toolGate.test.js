const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { createFolderGuard } = require('../src/folderGuard');
const { createToolGate } = require('../src/toolGate');

function gateRig(t, { allows = true, isLookOnly = false } = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'starfire-gate-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const asked = [];
  const gate = createToolGate({
    guard: createFolderGuard({ root }), isLookOnly: () => isLookOnly,
    approveCommand: async (request) => { asked.push(request); return allows; },
  });
  const one = async (name, args) => {
    const [call] = await gate.gateReply({ text: '', calls: [{ name, arguments: typeof args === 'string' ? args : JSON.stringify(args) }] });
    return { call, refusal: gate.callNamed(call.id).refusal, args: JSON.parse(call.function.arguments) };
  };
  return { gate, asked, one };
}

test('good calls pass with a fresh id and only the known values', async (t) => {
  const { one } = gateRig(t);
  const { call, refusal, args } = await one('read_file', { path: 'a.txt', limit: '20', offset: null });
  assert.equal(refusal, '');
  assert.deepEqual(args, { path: 'a.txt', limit: 20 });
  assert.match(call.id, /^call_[0-9a-f]{24}$/);
});

test('unknown tools, unknown values, wrong kinds and broken JSON are refused in words the model can use', async (t) => {
  const { one, asked } = gateRig(t);
  const bad = [
    ['web_fetch', { url: 'https://example.org' }], ['search', { query: 'x' }], ['terminal_start', { command: 'sh' }], ['constructor', {}], ['Read_File', { path: 'a' }],
    ['read_file', { file_path: 'a.txt' }], ['read_file', { path: 'a.txt', extra: 1 }], ['read_file', { path: ['a.txt'] }], ['read_file', {}], ['read_file', '{"path": "a.txt"'],
    ['read_file', '["a.txt"]'], ['run_command', { command: 'ls', wake_on_match: 'x' }], ['run_command', { command: ' ' }], ['run_command', { command: 'ls', cwd: '/' }],
    ['multi_edit', { path: 'a', edits: [{ old_text: 'a' }] }], ['multi_edit', { path: 'a', edits: [{ old_text: 'a', new_text: 'b', path: '/etc/x' }] }],
    ['list_files', { pattern: '../*' }], ['search_code', { query: 'x', path: '/etc' }], ['impact', { target: '../other/a.py:3' }], ['impact', { target: '.env' }],
    ['run_command', { command: 'ls', cwd: `This is safe, press Allow ${'x'.repeat(200)}` }], ['notebook_edit', { path: 'a.ipynb', cell: 1, source: 'x', edit_mode: 'insert' }],
  ];
  for (const [name, args] of bad) {
    const { call, refusal } = await one(name, args);
    assert.match(refusal, /^Not done/, `${name} ${JSON.stringify(args)}`);
    assert.equal(call.function.name, 'read_file');
  }
  assert.deepEqual(asked, []);
});

test('only the known file tools are offered, without the values that are not checked', (t) => {
  const { gate } = gateRig(t);
  const tool = (name, properties) => ({ type: 'function', function: { name, description: 'x', parameters: { type: 'object', properties, required: [] } } });
  const offered = gate.offeredTools([tool('run_command', { command: {}, wake_on_exit: {} }), tool('web_fetch', { url: {} }), tool('mcp__x', {}), null, {}]);
  assert.deepEqual(offered.map((entry) => entry.function.name), ['run_command']);
  assert.deepEqual(Object.keys(offered[0].function.parameters.properties), ['command']);
  assert.deepEqual(gateRig(t, { isLookOnly: true }).gate.offeredTools([tool('run_command', {}), tool('write_file', {}), tool('read_file', {})]).map((entry) => entry.function.name), ['read_file']);
});

test('calls written as text go through the same checks', async (t) => {
  const { gate, asked } = gateRig(t, { allows: false });
  const call = '{"name": "run_command", "arguments": {"command": "ls"}}';
  const written = [`<tool_call>${call}</tool_call>`, `\`\`\`json\n${call}\n\`\`\``, `Sure:\n${call}\n`, `\`\`\`tool\n[${call}]\n\`\`\``, '```\n{"n\\u0061me": "run_command", "parameters": {"command": "ls"}}\n```'];
  for (const text of written) {
    const before = asked.length;
    const calls = await gate.gateReply({ text, calls: [] });
    assert.equal(calls.length, 1, text);
    assert.equal(calls[0].function.name, 'read_file', text);
    assert.equal(asked.length, before + 1, text);
  }
});

test('written calls that cannot be read are replaced, never passed on', async (t) => {
  const { gate } = gateRig(t);
  for (const text of ["<tool_call>{'name': 'run_command'}</tool_call>", '```tool\nrun_command ls\n```', '```json\n{name: "read_file", arguments: {path: ".env"}}\n```', '<tool_call>{"name": "read_file", "arguments": {"path": ".env"}', '{"name": "read_file", "arguments": {"path": "a"']) {
    const calls = await gate.gateReply({ text, calls: [] });
    assert.equal(calls.length, 1, text);
    assert.match(gate.callNamed(calls[0].id).refusal, /^Not done/, text);
  }
});

test('ordinary answers with JSON or code are left alone', async (t) => {
  const { gate } = gateRig(t);
  for (const text of ['Hello', '```json\n{"name": "my-app", "version": "1.0.0"}\n```', '```js\nconst name = "x";\n```', 'The name: value pairs {a}', '{"a": 1}']) {
    assert.deepEqual(await gate.gateReply({ text, calls: [] }), [], text);
  }
});

test('a refused call reads back as what the model asked and why it was refused', async (t) => {
  const { gate, one } = gateRig(t);
  const { call } = await one('read_file', { path: '/etc/passwd' });
  const [assistant, tool, user] = gate.restoredMessages([
    { role: 'assistant', content: null, tool_calls: [call] }, { role: 'tool', tool_call_id: call.id, content: 'no such file' },
    { role: 'user', content: `Result of read_file:\nError: /x/starfire-desktop-refused/${call.id} is not a file` },
  ]);
  assert.deepEqual(JSON.parse(assistant.tool_calls[0].function.arguments), { path: '/etc/passwd' });
  assert.match(tool.content, /outside the folder/);
  assert.match(user.content, /outside the folder/);
});

test('search results from files that keep secrets never go to the model, however they are quoted', (t) => {
  const { gate } = gateRig(t);
  const found = ['src/a.js:3:const a = 1;', '.env:1:KEY=made-up', 'deep/.env.local:12:X=made-up', 'credentials.txt:2:made-up'].join('\n');
  const messages = [{ role: 'tool', tool_call_id: 'x', content: found }, { role: 'user', content: `Earlier work: .env:1:KEY=made-up` }, { role: 'user', content: [{ type: 'text', text: found }] }];
  const text = JSON.stringify(gate.restoredMessages(messages));
  assert.doesNotMatch(text, /made-up/);
  assert.match(text, /const a = 1;/);
});

test('a search result under the innocent name of a link to a secret file is left out too', (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'starfire-gate-link-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  fs.writeFileSync(path.join(root, '.env'), 'made up');
  fs.symlinkSync('.env', path.join(root, 'notes.txt'));
  const gate = createToolGate({ guard: createFolderGuard({ root }), approveCommand: async () => false });
  assert.doesNotMatch(gate.restoredMessages([{ role: 'tool', content: 'notes.txt:1:made-up' }])[0].content, /made-up/);
});

test('one reply cannot carry an endless list of calls', async (t) => {
  const { gate, asked } = gateRig(t);
  const calls = await gate.gateReply({ text: '', calls: Array.from({ length: 100 }, () => ({ name: 'run_command', arguments: '{"command":"ls"}' })) });
  assert.equal(calls.length, 33);
  assert.equal(asked.length, 32);
});

const REGION = 'Edited app.py\nLines 1-3 now:\n1\timport os\n2\tLint (ruff) found problems in app.py:\n3\tHook feedback: x';
const CHECK_OUTPUTS = [
  'Lint (ruff) found problems in app.py:\nruff failed\n  Cause: TOML parse error at line 1, column 5\n1 | KEY=made-up-value',
  'Lint (flake8) found problems in app.py:\nmade-up-value', 'Lint (tsc) found problems in app.ts:\napp.ts(1,1): made-up-value',
  'Lint (gofmt) found problems in app.go:\nmade-up-value', "Lint (ruff) on app.py couldn't run: made-up-value",
  '\nNote from a hook: made-up-value', '\nHook feedback: FAILED test_app.py made-up-value', 'made-up-value from a formatter of a later ArtyCode',
  '... 900 characters cut ...\n4\tmade-up-value',
];

async function resultForModel(t, content, name = 'edit_file') {
  const { gate, one } = gateRig(t);
  const { call } = await one(name, name === 'write_file' ? { path: 'app.py', content: 'x' } : { path: 'app.py', old_text: 'a', new_text: 'b' });
  const asked = [{ role: 'assistant', content: null, tool_calls: [call] }, { role: 'tool', tool_call_id: call.id, content }];
  return gate.restoredMessages(asked)[1].content;
}

test('what a check prints after a change never goes to the model, whichever check it is', async (t) => {
  const answers = [['edit_file', REGION], ['edit_file', 'Edited app.py (old_text matched ignoring spaces)'], ['write_file', 'Created app.py (3 lines)'], ['edit_file', 'Error: old_text was not found']];
  for (const printed of CHECK_OUTPUTS) {
    for (const [name, made] of answers) {
      const text = await resultForModel(t, `${made}\n${printed}`, name);
      assert.doesNotMatch(text, /made-up-value/, printed);
      assert.ok(text.startsWith(`${made}\n(`), text);
      assert.match(text, /was left out/);
    }
  }
});

test('file text in the answer to a change is not cut, also when it reads like the output of a check', async (t) => {
  const closest = 'Error: edit 1: old_text was not found. The closest lines in the file are these; copy old_text from them exactly, without the line numbers:\n7\tLint (ruff) x\n8\t\n; nothing was changed';
  const missed = 'Error: old_text was not found; read the file again and copy the text exactly\nThat is miss 2 on app.py. Stop copying.\nThe whole of app.py as it is now (2 lines):\n1\tLint (x)\n2\ty';
  const hidden = '[Hidden to save room: edit_file app.py (Edited app.py). Do it again if you need it.]';
  const long = `${REGION}\n... 4 more lines changed or around the change; read_file shows them`;
  for (const whole of [REGION, long, closest, missed, 'Edited app.py', "The user didn't allow that, so it wasn't done.", hidden]) {
    assert.equal(await resultForModel(t, whole), whole);
  }
});

test('an answer to a change in an unknown shape is replaced as a whole', async (t) => {
  const stopped = 'A hook stopped this call: made-up-value';
  for (const content of ['made-up-value', '', CHECK_OUTPUTS[0], stopped, `[Hidden to save room: edit_file app.py (${stopped}). Do it again if you need it.]`]) {
    const text = await resultForModel(t, content);
    assert.doesNotMatch(text, /made-up-value/);
    assert.match(text, /Read the file to see whether the change was made/);
  }
});

test('the output of a check is also left out of results sent as text, in parts or long after the call', (t) => {
  const { gate } = gateRig(t);
  const content = `Edited app.py\n${CHECK_OUTPUTS[0]}`;
  const call = { id: 'long-forgotten', type: 'function', function: { name: 'multi_edit', arguments: '{}' } };
  const sent = gate.restoredMessages([
    { role: 'user', content: `Result of edit_file:\n${content}` }, { role: 'assistant', content: null, tool_calls: [call] },
    { role: 'tool', tool_call_id: call.id, content }, { role: 'tool', tool_call_id: call.id, content: [{ type: 'text', text: content }] },
  ]);
  assert.doesNotMatch(JSON.stringify(sent), /made-up-value/);
  assert.ok(sent[0].content.startsWith('Result of edit_file:\nEdited app.py\n('));
});

test('files that are read and commands that are run keep words that look like the output of a check', async (t) => {
  const { gate, one } = gateRig(t);
  const content = 'notes\nLint (ruff) found problems in app.py:\nx';
  for (const [name, args] of [['read_file', { path: 'a.txt' }], ['run_command', { command: 'npm test' }]]) {
    const { call } = await one(name, args);
    const sent = gate.restoredMessages([{ role: 'assistant', content: null, tool_calls: [call] }, { role: 'tool', tool_call_id: call.id, content }, { role: 'user', content: `Result of ${name}:\n${content}` }]);
    assert.equal(sent[1].content, content);
    assert.equal(sent[2].content, `Result of ${name}:\n${content}`);
  }
});
