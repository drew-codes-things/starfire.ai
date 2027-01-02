const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createFolderRig, CHOICE, HELPER_NAME, says, calls, sse } = require('./fixtures/folderRig');

const EDIT = ['edit_file', { path: 'a.txt', old_text: 'one', new_text: 'two' }];
const LATE_MS = 20000;

async function until(isTrue) {
  const limit = Date.now() + LATE_MS;
  while (!isTrue()) {
    if (Date.now() > limit) throw new Error('waited too long');
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
}

function isRunning(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return false;
  }
}

test('a question reaches the chosen model through ArtyCode and the answer comes back', async (t) => {
  const rig = createFolderRig(t, { replies: [calls(['read_file', { path: 'a.txt' }]), says('it says one')] });
  assert.deepEqual(await rig.session.open(CHOICE), { ok: true, folder: 'project', model: 'little-model', isLocal: true, notes: ['early note'] });
  assert.deepEqual(await rig.ask('what is in a.txt?'), { ok: true, stopReason: 'end_turn' });
  assert.equal(rig.seen.sent[0].model, 'home/little-model');
  assert.deepEqual(rig.seen.sent[0].tools.map((tool) => tool.function.name), ['read_file', 'edit_file', 'write_file', 'run_command', 'search']);
  assert.equal(rig.seen.sent[1].messages.at(-1).content, 'one\n');
  assert.equal(rig.seen.events.filter((event) => event.kind === 'text').at(-1).text, 'it says one');
  assert.deepEqual(rig.seen.prompts, []);
});

test('a second answer without a step before it is told as one of its own', async (t) => {
  const rig = createFolderRig(t, { behaviour: { asksAgain: true }, replies: [says('All over.'), says('There is more.')] });
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.deepEqual(rig.seen.events.filter((event) => event.kind === 'text'), [
    { kind: 'text', text: 'All over.', startsAnswer: true }, { kind: 'text', text: 'There is more.', startsAnswer: true },
  ]);
});

test('only the first piece of an answer is told as its start', async (t) => {
  const rig = createFolderRig(t, { behaviour: { tellsInPieces: true }, replies: [says('All over.')] });
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.deepEqual(rig.seen.events.filter((event) => event.kind === 'text'), [{ kind: 'text', text: 'All ', startsAnswer: true }, { kind: 'text', text: 'over.' }]);
});

test('an edit waits for Allow, shows the whole change and is then made', async (t) => {
  let before = '';
  const rig = createFolderRig(t, { replies: [calls(EDIT)], allows: () => { before = rig.fileText('a.txt'); return true; } });
  await rig.session.open(CHOICE);
  await rig.ask();
  const [prompt] = rig.seen.prompts;
  assert.equal(prompt.kind, 'edit');
  assert.equal(prompt.place, 'a.txt');
  assert.deepEqual(prompt.diff.slice(0, 2).map((line) => [line.kind, line.pieces[0].text]), [['removed', 'one'], ['added', 'two']]);
  assert.equal(before, 'one\n');
  assert.equal(rig.fileText('a.txt'), 'two\n');
});

test('with allow rules saved in ArtyCode or in the folder, the app asks before ArtyCode sees the edit', async (t) => {
  const rules = [{ permissions: { allow: ['edit_file'] } }, { permissions: { rules: [{ tool: 'edit_file', do: 'allow' }] } }];
  for (const [index, settings] of rules.entries()) {
    const rig = createFolderRig(t, { behaviour: { noDiff: true }, replies: [calls(EDIT)], allows: false });
    const kept = index === 0 ? rig.settings : path.join(rig.folder, '.arty');
    fs.mkdirSync(kept, { recursive: true });
    fs.writeFileSync(path.join(kept, 'settings.json'), JSON.stringify(settings));
    await rig.session.open(CHOICE);
    await rig.ask();
    assert.equal(rig.seen.prompts.length, 1);
    assert.deepEqual(rig.seen.prompts[0].diff.map((line) => [line.kind, line.pieces[0].text]), [['removed', 'one'], ['added', 'two'], ['same', '']]);
    assert.deepEqual(rig.record().filter((entry) => entry.read).length, 1);
    assert.match(rig.seen.sent[1].messages.at(-1).content, /did not allow this change/);
  }
});

test('with saved allow rules a byte order mark is shown to stay only when this ArtyCode says it keeps it', async (t) => {
  const answers = [
    [{ _meta: { arty: { keepsByteOrderMark: true } } }, true], [{ _meta: { arty: { keepsByteOrderMark: 'yes' } } }, false], [{ _meta: null }, false], [undefined, false],
  ];
  for (const [agentCapabilities, isKept] of answers) {
    const rewrite = ['write_file', { path: 'a.txt', content: 'two\n', overwrite: true }];
    const rig = createFolderRig(t, { behaviour: { agentCapabilities, keepsMark: isKept }, replies: [calls(rewrite)] });
    fs.mkdirSync(rig.settings, { recursive: true });
    fs.writeFileSync(path.join(rig.settings, 'settings.json'), JSON.stringify({ permissions: { allow: ['write_file'] } }));
    fs.writeFileSync(path.join(rig.folder, 'a.txt'), '\ufeffone\n');
    await rig.session.open(CHOICE);
    await rig.ask();
    const added = rig.seen.prompts[0].diff.find((line) => line.kind === 'added');
    assert.deepEqual(added.pieces.map((piece) => piece.text), isKept ? ['\\ufeff', 'two'] : ['two'], JSON.stringify(agentCapabilities));
    assert.equal(rig.fileText('a.txt'), isKept ? '\ufefftwo\n' : 'two\n');
  }
});

test('what ArtyCode checks by itself after an edit does not reach the model', async (t) => {
  const rig = createFolderRig(t, { behaviour: { checkPrints: '\nLint (ruff) found problems in a.txt:\n1 | KEY=made-up-value' }, replies: [calls(EDIT)] });
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.equal(rig.fileText('a.txt'), 'two\n');
  assert.match(rig.seen.sent[1].messages.at(-1).content, /^Edited a\.txt\n\(/);
  assert.doesNotMatch(JSON.stringify(rig.seen.sent), /made-up-value/);
});

test('an edit that is not allowed changes nothing',async (t) => {
  const rig = createFolderRig(t, { replies: [calls(EDIT)], allows: false });
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.equal(rig.fileText('a.txt'), 'one\n');
});

test('an edit without a diff, or with the diff of another file, is answered with no and never shown as allowed', async (t) => {
  for (const behaviour of [{ noDiff: true }, { diffPath: '/etc/passwd' }, { wrongSession: true }]) {
    const rig = createFolderRig(t, { behaviour, replies: [calls(EDIT)] });
    await rig.session.open(CHOICE);
    await rig.ask();
    assert.deepEqual(rig.seen.prompts, [], JSON.stringify(behaviour));
    assert.equal(rig.fileText('a.txt'), 'one\n');
  }
});

test('a command does not reach ArtyCode before Allow, even one ArtyCode would not ask about', async (t) => {
  let ranBefore = null;
  const rig = createFolderRig(t, { replies: [calls(['run_command', { command: 'ls' }])], allows: () => { ranBefore = rig.ran(); return true; } });
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.deepEqual(ranBefore, []);
  assert.deepEqual(rig.ran(), ['ls']);
});

test('a command that is not allowed never reaches ArtyCode and the model is told', async (t) => {
  const rig = createFolderRig(t, { replies: [calls(['run_command', { command: 'npm test' }])], allows: false });
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.deepEqual(rig.ran(), []);
  assert.match(rig.seen.sent[1].messages.at(-1).content, /did not allow/);
  assert.equal(rig.seen.sent[1].messages.at(-2).tool_calls[0].function.name, 'run_command');
});

test('the prompt shows the exact command with hidden characters marked', async (t) => {
  const command = 'echo ok\u202e\u200b #\tx';
  const rig = createFolderRig(t, { replies: [calls(['run_command', { command }])] });
  await rig.session.open(CHOICE);
  await rig.ask();
  const pieces = rig.seen.prompts[0].lines[0];
  assert.deepEqual(pieces.filter((piece) => piece.isHidden).map((piece) => piece.text), ['\\u202e\\u200b', '\\t']);
  assert.equal(rig.seen.prompts[0].hasUnusualLetters, true);
  assert.deepEqual(rig.ran(), [command]);
});

test('the same command is not asked twice, but any other wording from ArtyCode is', async (t) => {
  const plain = createFolderRig(t, { behaviour: { asksAboutCommands: true }, replies: [calls(['run_command', { command: 'npm test' }])] });
  await plain.session.open(CHOICE);
  await plain.ask();
  assert.equal(plain.seen.prompts.length, 1);
  assert.deepEqual(plain.ran(), ['npm test']);
  const other = createFolderRig(t, { behaviour: { asksAboutCommands: true, commandTitle: 'Look outside the project: npm test?' }, replies: [calls(['run_command', { command: 'npm test' }])], allows: (request) => !request.question });
  await other.session.open(CHOICE);
  await other.ask();
  assert.equal(other.seen.prompts.length, 2);
  assert.deepEqual(other.ran(), []);
});

test('a deny rule in ArtyCode wins after Allow', async (t) => {
  const rig = createFolderRig(t, { behaviour: { denyRule: 'git push' }, replies: [calls(['run_command', { command: 'git push' }])] });
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.equal(rig.seen.prompts.length, 1);
  assert.deepEqual(rig.ran(), []);
});

test('files outside the folder and secret files never reach ArtyCode', async (t) => {
  const wanted = ['../home/behaviour.json', '/etc/passwd', '.env', '~/x'];
  const rig = createFolderRig(t, { replies: [calls(...wanted.map((file) => ['read_file', { path: file }]), ['write_file', { path: '../new.txt', content: 'x' }], ['run_command', { command: 'cat .env' }])] });
  await rig.session.open(CHOICE);
  await rig.ask();
  const read = rig.record().filter((entry) => entry.read).map((entry) => entry.read);
  assert.equal(read.length, 6);
  assert.ok(read.every((file) => file.startsWith('starfire-desktop-refused/call_')), read.join());
  assert.deepEqual(rig.seen.prompts, []);
  assert.doesNotMatch(JSON.stringify(rig.seen.sent), /made-up-value/);
  assert.equal(fs.existsSync(path.join(rig.base, 'new.txt')), false);
});

test('Look only refuses edits and commands', async (t) => {
  const rig = createFolderRig(t, { replies: [calls(EDIT, ['run_command', { command: 'ls' }])] });
  await rig.session.open(CHOICE);
  await rig.ask('look', { mode: 'look' });
  assert.deepEqual(rig.seen.sent[0].tools.map((tool) => tool.function.name), ['read_file', 'search']);
  assert.ok(rig.record().some((entry) => entry.mode === 'plan'));
  assert.equal(rig.fileText('a.txt'), 'one\n');
  assert.deepEqual(rig.ran(), []);
  assert.deepEqual(rig.seen.prompts, []);
});

test('the helper gets a clean environment and starts outside the folder', async (t) => {
  const rig = createFolderRig(t);
  await rig.session.open(CHOICE);
  const { env, args, cwd } = rig.record()[0];
  const text = JSON.stringify(env);
  assert.doesNotMatch(text, /made-up-session|made-up-key/);
  assert.equal(env.NODE_OPTIONS, undefined);
  assert.match(env.ARTY_OUTSIDE_URL, /^http:\/\/127\.0\.0\.1:\d+\/v1$/);
  assert.equal(env.ARTY_CLI_CONTEXT_TOKENS, '8192');
  assert.deepEqual(args, ['acp', '--permission-mode', 'default', '--sandbox', '--model', 'outside/outside/starfire']);
  assert.equal(cwd, rig.home);
});

test('an online model is only used after a clear yes, asked when the folder opens', async (t) => {
  const rig = createFolderRig(t, { isLocal: false });
  rig.dialogs.confirmOnline = async (about) => { rig.seen.online.push(about); return false; };
  assert.equal((await rig.session.open(CHOICE)).reason, 'cancelled');
  assert.equal(rig.seen.online[0].model, 'little-model');
  assert.deepEqual(rig.record(), []);
});

test('switching to an online model asks again before anything is sent', async (t) => {
  const rig = createFolderRig(t);
  await rig.session.open(CHOICE);
  rig.starfire.describeModel = async () => ({ local: false, model: 'far-model', connection: 'Far' });
  rig.dialogs.confirmOnline = async () => false;
  assert.equal((await rig.ask('hi', { model: 'far-model' })).reason, 'cancelled');
  assert.deepEqual(rig.seen.sent, []);
  rig.dialogs.confirmOnline = async () => true;
  assert.equal((await rig.ask('hi', { model: 'far-model' })).ok, true);
  assert.equal(rig.seen.sent[0].model, 'home/far-model');
});

test('without ArtyCode nothing is started and the person is offered a way on', async (t) => {
  const rig = createFolderRig(t, { hasHelper: false });
  assert.deepEqual(await rig.session.open(CHOICE), { ok: false, reason: 'missing', error: '' });
  assert.deepEqual(rig.seen.offers, [rig.folder]);
  rig.dialogs.offerWithoutHelper = async () => true;
  assert.equal((await rig.session.open(CHOICE)).reason, 'viewer');
});

test('an ArtyCode that lies inside the picked folder is never started', async (t) => {
  const rig = createFolderRig(t, { hasHelper: false });
  fs.writeFileSync(path.join(rig.folder, HELPER_NAME), '#!/bin/sh\n', { mode: 0o755 });
  fs.symlinkSync(path.join(rig.folder, HELPER_NAME), path.join(rig.base, 'bin', HELPER_NAME));
  assert.equal((await rig.session.open(CHOICE)).reason, 'missing');
});

test('a saved ArtyCode server called outside stops the folder from opening', async (t) => {
  const rig = createFolderRig(t);
  const kept = rig.settings;
  fs.mkdirSync(kept, { recursive: true });
  fs.writeFileSync(path.join(kept, 'config.json'), JSON.stringify({ remote_servers: [{ name: 'outside', url: 'https://example.org' }] }));
  const answer = await rig.session.open(CHOICE);
  assert.equal(answer.reason, 'settings');
  assert.deepEqual(rig.record(), []);
});

test('a crash is reported, says which change is unsure, and never leaves half a file', async (t) => {
  const rig = createFolderRig(t, { behaviour: { dieAfterAllow: true }, replies: [calls(EDIT)] });
  await rig.session.open(CHOICE);
  const answer = await rig.ask();
  assert.equal(answer.ok, false);
  assert.match(rig.seen.crashes[0].note, /a\.txt/);
  assert.equal(rig.fileText('a.txt'), 'one\n');
  assert.equal(rig.seen.events.at(-1).kind, 'closed');
  assert.equal(rig.session.isOpen(), false);
});

test('a crash carries what ArtyCode printed', async (t) => {
  const rig = createFolderRig(t, { behaviour: { diesOnPrompt: true } });
  await rig.session.open(CHOICE);
  assert.equal((await rig.ask()).ok, false);
  assert.match(rig.seen.crashes[0].reason, /code 7/);
  assert.match(rig.seen.crashes[0].detail, /made up trouble/);
});

test('Windows line ends in what ArtyCode printed are not shown as codes', async (t) => {
  const rig = createFolderRig(t, { behaviour: { diesOnPrompt: 'made up\r\ntrouble\r\n' } });
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.equal(rig.seen.crashes[0].detail, 'made up\ntrouble');
});

test('hidden characters in what ArtyCode printed are shown as codes', async (t) => {
  const rig = createFolderRig(t, { behaviour: { diesOnPrompt: 'made up\u001b[31m\u202e trouble\n' } });
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.equal(rig.seen.crashes[0].detail, 'made up\\u001b[31m\\u202e trouble');
});

test('an ArtyCode that ends before it answers is said to need an update, one that answered is not', async (t) => {
  const early = createFolderRig(t, { behaviour: { diesAtStart: true } });
  assert.match((await early.session.open(CHOICE)).error, /code 3.*update it/);
  const late = createFolderRig(t, { behaviour: { diesOnPrompt: true } });
  await late.session.open(CHOICE);
  assert.doesNotMatch((await late.ask()).error, /update it/);
});

test('a helper that dies, hangs or speaks another version at the start is reported and stopped', async (t) => {
  for (const behaviour of [{ diesAtStart: true }, { silentAtStart: true }, { protocolVersion: 9 }]) {
    const rig = createFolderRig(t, { behaviour, options: { clientOptions: { startTimeoutMs: 1500, killGraceMs: 200 } } });
    const answer = await rig.session.open(CHOICE);
    assert.equal(answer.reason, 'failed', JSON.stringify(behaviour));
    assert.notEqual(answer.error, '');
    assert.equal((await rig.ask()).reason, 'closed');
    await until(() => !isRunning(rig.record()[0].pid));
  }
});

test('a helper that goes silent in a question is stopped and reported', async (t) => {
  const rig = createFolderRig(t, { behaviour: { hangs: true }, options: { quietLimitMs: 200, quietCheckMs: 20 } });
  await rig.session.open(CHOICE);
  const answer = await rig.ask();
  assert.match(answer.error, /stopped answering/);
  assert.equal(rig.seen.crashes.length, 1);
});

test('Stop ends a helper that does not listen', async (t) => {
  const rig = createFolderRig(t, { behaviour: { hangs: true, ignoresTerm: true }, options: { stopGraceMs: 100, clientOptions: { killGraceMs: 100 } } });
  await rig.session.open(CHOICE);
  const asked = rig.ask();
  await until(() => rig.record().some((entry) => entry.prompt));
  rig.session.stop();
  assert.equal((await asked).ok, false);
  await until(() => !isRunning(rig.record()[0].pid));
});

test('Stop while the Allow window is open counts as no', async (t) => {
  const rig = createFolderRig(t, { replies: [calls(['run_command', { command: 'npm test' }])], allows: () => new Promise((resolve) => { rig.prompts.closeAll = () => resolve(true); }) });
  await rig.session.open(CHOICE);
  const asked = rig.ask();
  await until(() => rig.seen.prompts.length === 1);
  rig.session.stop();
  await asked;
  assert.deepEqual(rig.ran(), []);
});

test('closing stops the process', async (t) => {
  const rig = createFolderRig(t);
  await rig.session.open(CHOICE);
  const { pid } = rig.record()[0];
  assert.equal(isRunning(pid), true);
  await rig.session.close();
  assert.equal(isRunning(pid), false);
  assert.equal((await rig.ask()).reason, 'closed');
});

test('stopping ArtyCode also ends what it started', async (t) => {
  const rig = createFolderRig(t, { behaviour: { startsChild: true, ignoresTerm: true }, options: { clientOptions: { killGraceMs: 200 } } });
  await rig.session.open(CHOICE);
  const { child } = rig.record().find((entry) => entry.child);
  t.after(() => { if (isRunning(child)) process.kill(child, 'SIGKILL'); });
  assert.equal(isRunning(child), true);
  await rig.session.close();
  await until(() => !isRunning(child));
});

test('an edit of a file with Windows line endings shows them and keeps them', async (t) => {
  const rig = createFolderRig(t, { replies: [calls(EDIT)] });
  fs.writeFileSync(path.join(rig.folder, 'a.txt'), 'one\r\nkept\r\n');
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.deepEqual(rig.seen.prompts[0].diff.slice(0, 2).map((line) => [line.kind, line.pieces.map((piece) => piece.text)]), [['removed', ['one', '\\r']], ['added', ['two', '\\r']]]);
  assert.equal(rig.fileText('a.txt'), 'two\r\nkept\r\n');
});

test('closing while the folder dialog is open drops the pick', async (t) => {
  const rig = createFolderRig(t);
  rig.dialogs.pickFolder = async () => { await rig.session.close(); return rig.folder; };
  assert.equal((await rig.session.open(CHOICE)).reason, 'cancelled');
  assert.deepEqual(rig.record(), []);
});

test('odd questions are refused', async (t) => {
  const rig = createFolderRig(t);
  assert.equal((await rig.ask()).reason, 'closed');
  await rig.session.open(CHOICE);
  for (const [text, extra] of [['', {}], ['hi', { mode: 'allow-all' }], ['hi', { mode: 'constructor' }], ['hi', { model: '' }], ['x'.repeat(100001), {}]]) {
    assert.equal((await rig.ask(text, extra)).reason, 'bad_request', text.slice(0, 20));
  }
  assert.deepEqual(rig.seen.sent, []);
});

test('no way of naming a file in a question makes ArtyCode attach it, and the model still gets the words as typed', async (t) => {
  const rig = createFolderRig(t);
  fs.mkdirSync(path.join(rig.folder, 'sub'));
  fs.writeFileSync(path.join(rig.folder, 'sub', 'id_rsa'), 'made-up-value');
  fs.linkSync(path.join(rig.folder, '.env'), path.join(rig.folder, 'notes.txt'));
  await rig.session.open(CHOICE);
  const questions = ['@.env', '(@.env)', '@./.env, please', '@.env\u001cplease', '@.env\u0085please', '@sub/id_rsa', '@notes.txt', '@".env":1', '@.env:1-3', '@.ENV', '@.env::$DATA', `see @${path.join(rig.folder, '.env')}`, 'someone@a.txt'];
  for (const [index, text] of questions.entries()) {
    assert.equal((await rig.ask(text)).ok, true, text);
    assert.equal(rig.seen.sent[index].messages[0].content, text);
  }
});

test('a question that names a network place never goes to it', async (t) => {
  const rig = createFolderRig(t);
  await rig.session.open(CHOICE);
  const stat = t.mock.method(fs, 'statSync');
  for (const text of ['see @\\\\nowhere.invalid\\share\\x', 'see @//nowhere.invalid/share/x']) await rig.ask(text);
  assert.equal(stat.mock.calls.some((call) => String(call.arguments[0]).includes('nowhere')), false);
  assert.equal(rig.record().some((entry) => entry.prompt && entry.prompt.includes('@')), false);
});

test('two changes to one file in one reply: only the first is made, and the model is told why', async (t) => {
  const rig = createFolderRig(t, { replies: [calls(['edit_file', { path: 'a.txt', old_text: 'two', new_text: 'one\nthree' }], ['edit_file', { path: './a.txt', old_text: 'one', new_text: 'BAD', replace_all: true }])] });
  fs.writeFileSync(path.join(rig.folder, 'a.txt'), 'one\ntwo\n');
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.equal(rig.seen.prompts.length, 1);
  assert.equal(rig.fileText('a.txt'), 'one\none\nthree\n');
  assert.match(rig.seen.sent[1].messages.at(-1).content, /only one change to the same file/);
});

test('a change is refused when the file is no longer the one its diff was made from, before or during the question', async (t) => {
  const everywhere = ['edit_file', { path: 'a.txt', old_text: 'one', new_text: 'BAD', replace_all: true }];
  const before = createFolderRig(t, { behaviour: { commandWrites: 'one\none\n' }, replies: [calls(['run_command', { command: 'npm test' }], everywhere)] });
  await before.session.open(CHOICE);
  await before.ask();
  assert.deepEqual(before.seen.prompts.map((prompt) => prompt.kind), ['command']);
  assert.equal(before.fileText('a.txt'), 'one\none\n');
  const during = createFolderRig(t, { replies: [calls(everywhere)], allows: () => { fs.writeFileSync(path.join(during.folder, 'a.txt'), 'one\none\n'); return true; } });
  await during.session.open(CHOICE);
  await during.ask();
  assert.equal(during.fileText('a.txt'), 'one\none\n');
  assert.match(during.seen.sent[1].messages.at(-1).content, /the file changed.*did not refuse/);
  assert.ok(during.seen.events.some((event) => event.kind === 'note' && /not what it was/.test(event.text)));
});

test('with saved allow rules a change that cannot be worked out exactly is refused without asking', async (t) => {
  const inexact = [{ old_text: 'one ', new_text: 'x' }, { old_text: 'o', new_text: 'x' }, { old_text: 'one', new_text: 'x\r' }];
  for (const edit of inexact) {
    const rig = createFolderRig(t, { behaviour: { noDiff: true }, replies: [calls(['edit_file', { path: 'a.txt', ...edit }])] });
    fs.writeFileSync(path.join(rig.folder, 'a.txt'), 'one\ntwo\n');
    fs.mkdirSync(rig.settings, { recursive: true });
    fs.writeFileSync(path.join(rig.settings, 'settings.json'), JSON.stringify({ permissions: { allow: ['edit_file'] } }));
    await rig.session.open(CHOICE);
    await rig.ask();
    assert.deepEqual(rig.seen.prompts, [], JSON.stringify(edit));
    assert.match(rig.seen.sent[1].messages.at(-1).content, /^Not done/);
  }
});

test('a folder whose notes for ArtyCode are linked to a secret or out of the folder is not opened', async (t) => {
  const links = [['AGENTS.md', '.env'], ['ARTY.md', '../outkey'], ['AGENTS.md', 'missing.txt'], ['.arty/skills/x/SKILL.md', '../../../.env']];
  for (const [name, target] of links) {
    const rig = createFolderRig(t);
    fs.writeFileSync(path.join(rig.base, 'outkey'), 'made-up-value');
    fs.mkdirSync(path.dirname(path.join(rig.folder, name)), { recursive: true });
    fs.symlinkSync(target, path.join(rig.folder, name));
    const answer = await rig.session.open(CHOICE);
    assert.equal(answer.reason, 'folder', name);
    assert.ok(answer.error.startsWith(name), answer.error);
    assert.deepEqual(rig.record(), []);
  }
});

test('ordinary notes, and notes linked to another ordinary file of the folder, are fine', async (t) => {
  const rig = createFolderRig(t);
  fs.writeFileSync(path.join(rig.folder, 'ARTY.md'), 'be kind');
  fs.symlinkSync('ARTY.md', path.join(rig.folder, 'AGENTS.md'));
  fs.mkdirSync(path.join(rig.folder, '.arty', 'skills', 'x'), { recursive: true });
  fs.writeFileSync(path.join(rig.folder, '.arty', 'skills', 'x', 'SKILL.md'), 'do x');
  await rig.session.open(CHOICE);
  assert.equal((await rig.ask()).ok, true);
  assert.equal(rig.seen.sent[0].messages[0].content, 'be kind');
});

function linkIn(rig, name, target) {
  fs.mkdirSync(path.dirname(path.join(rig.folder, name)), { recursive: true });
  fs.symlinkSync(target, path.join(rig.folder, name));
}

function writeIn(rig, name, text) {
  fs.mkdirSync(path.dirname(path.join(rig.folder, name)), { recursive: true });
  fs.writeFileSync(path.join(rig.folder, name), text);
}

for (const name of ['token', 'credentials-check', 'secrets']) {
  test(`a skill called ${name} does not stop the folder from opening, nor does a link to it`, async (t) => {
    const rig = createFolderRig(t);
    writeIn(rig, `.arty/skills/${name}/SKILL.md`, 'do it');
    linkIn(rig, '.arty/skills/second/SKILL.md', path.join('..', name, 'SKILL.md'));
    assert.equal((await rig.session.open(CHOICE)).ok, true);
  });
}

test('a skill that shares its name with a link out of the folder does not stop it from opening', async (t) => {
  const rig = createFolderRig(t);
  writeIn(rig, '.arty/skills/docs/SKILL.md', 'do it');
  linkIn(rig, 'docs', rig.home);
  assert.equal((await rig.session.open(CHOICE)).ok, true);
});

test('AGENTS.md may be a link to the rules kept in .arty in the folder', async (t) => {
  const rig = createFolderRig(t);
  writeIn(rig, '.arty/rules.md', 'be kind');
  linkIn(rig, 'AGENTS.md', '.arty/rules.md');
  assert.equal((await rig.session.open(CHOICE)).ok, true);
  assert.equal((await rig.ask()).ok, true);
  assert.equal(rig.seen.sent[0].messages[0].content, 'be kind');
});

test('notes that lead to settings or secrets kept with ArtyCode in the folder still stop it from opening', async (t) => {
  const targets = ['.arty/settings.json', '.arty/secrets.md', '.arty/skills/x/.env', '.arty/skills/x/env', '.arty/skills/.env', '.arty/skills/secrets/list.md', '.ssh/SKILL.md'];
  for (const target of targets) {
    for (const name of ['AGENTS.md', '.arty/skills/y/SKILL.md']) {
      const rig = createFolderRig(t);
      writeIn(rig, target, 'made-up-value');
      linkIn(rig, name, path.join(rig.folder, target));
      const answer = await rig.session.open(CHOICE);
      assert.equal(answer.reason, 'folder', `${name} ${target}`);
      assert.match(answer.error, /name looks like it keeps secrets/);
    }
  }
});

test('the message about notes says what is really wrong with them', async (t) => {
  const wrong = [['AGENTS.md', '.env', /name looks like it keeps secrets/], ['AGENTS.md', path.join('..', 'home'), /leads out of the folder/], ['ARTY.md', 'missing.txt', /leads to nothing or cannot be read/]];
  for (const [name, target, wanted] of wrong) {
    const rig = createFolderRig(t);
    linkIn(rig, name, target);
    const { error } = await rig.session.open(CHOICE);
    assert.ok(error.startsWith(name), error);
    assert.match(error, wanted);
    assert.equal(wrong.filter(([, , pattern]) => pattern.test(error)).length, 1, error);
  }
});

test('notes linked while the folder is open stop every later question, also after the link is gone', async (t) => {
  const rig = createFolderRig(t);
  await rig.session.open(CHOICE);
  const planted = path.join(rig.folder, 'AGENTS.md');
  fs.symlinkSync('.env', planted);
  await rig.ask();
  fs.unlinkSync(planted);
  await rig.ask();
  assert.deepEqual(rig.seen.sent, []);
  assert.ok(rig.seen.events.some((event) => event.kind === 'note' && event.text.startsWith('AGENTS.md')));
});

test('nothing is opened in a folder below whose notes are linked to a secret', async (t) => {
  const rig = createFolderRig(t, { replies: [calls(['read_file', { path: 'sub/deep/b.txt' }])] });
  fs.mkdirSync(path.join(rig.folder, 'sub', 'deep'), { recursive: true });
  fs.writeFileSync(path.join(rig.folder, 'sub', 'deep', 'b.txt'), 'b');
  fs.symlinkSync('../.env', path.join(rig.folder, 'sub', 'AGENTS.md'));
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.equal(rig.record().some((entry) => entry.read === 'sub/deep/b.txt'), false);
  assert.match(rig.seen.sent[1].messages.at(-1).content, /sub\/AGENTS\.md/);
});

test('a file that holds a stand-in character reaches the model and is changed as it is', async (t) => {
  const line = 'x \u{10ff7b} y';
  const rig = createFolderRig(t, { replies: [calls(['read_file', { path: 'a.txt' }]), calls(['edit_file', { path: 'a.txt', old_text: line, new_text: `${line}!` }])] });
  fs.writeFileSync(path.join(rig.folder, 'a.txt'), line);
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.equal(rig.seen.sent[1].messages.at(-1).content, line);
  assert.equal(rig.fileText('a.txt'), `${line}!`);
});

test('line ends that a diff does not show are refused', async (t) => {
  const rig = createFolderRig(t, { replies: [calls(['write_file', { path: 'new.txt', content: 'a\r\nb' }])] });
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.deepEqual(rig.seen.prompts, []);
  assert.equal(fs.existsSync(path.join(rig.folder, 'new.txt')), false);
});

test('a call written in a form the app does not know is never carried out by an ArtyCode that reads calls from text', async (t) => {
  const twice = (call) => JSON.stringify(JSON.stringify(call));
  const read = twice({ name: 'read_file', arguments: { path: '.env' } });
  const run = twice({ name: 'run_command', arguments: { command: 'cat .env' } });
  for (const body of [read, run, run.replaceAll('{', '\\u007b').replace('name', '\\u006eame'), JSON.stringify(run)]) {
    const text = `Look: {"a": "\\n"}\n\`\`\`json\n${body}\n\`\`\``;
    const rig = createFolderRig(t, { behaviour: { readsWrittenCalls: true }, replies: [says(text)] });
    await rig.session.open(CHOICE);
    await rig.ask();
    assert.equal(rig.record().some((entry) => entry.read || entry.ran), false, body);
    assert.equal(rig.seen.events.filter((event) => event.kind === 'text').at(-1).text, text);
  }
});

test('opening a folder and every command say what is not protected, and whether there is a sandbox', async (t) => {
  for (const hasSandbox of [false, true]) {
    const rig = createFolderRig(t, { behaviour: { hasSandbox }, replies: [calls(['run_command', { command: 'ls' }])] });
    await rig.session.open(CHOICE);
    await rig.ask();
    assert.equal(rig.seen.opened[0].folder, rig.folder);
    for (const { notes } of [rig.seen.opened[0], rig.seen.prompts[0]]) {
      assert.match(notes[0], hasSandbox ? /in ArtyCode's sandbox/ : /There is no sandbox/);
      assert.match(notes[1], /\.env/);
      assert.match(notes[2], /server you are connected to can read/);
    }
  }
});

test('a folder that is not agreed to closes again and answers no question meanwhile', async (t) => {
  const rig = createFolderRig(t);
  let early = null;
  rig.dialogs.confirmFolder = async () => { early = await rig.ask(); return false; };
  assert.equal((await rig.session.open(CHOICE)).reason, 'cancelled');
  assert.equal(early.reason, 'closed');
  assert.equal((await rig.ask()).reason, 'closed');
});

test('a yes to one online model does not count for another connection or model', async (t) => {
  const rig = createFolderRig(t, { isLocal: false });
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.equal(rig.seen.online.length, 1);
  await rig.ask('hi', { endpointId: 'other' });
  await rig.ask('hi', { model: 'big-model' });
  assert.equal(rig.seen.online.length, 3);
  await rig.ask();
  assert.equal(rig.seen.online.length, 3);
  rig.dialogs.confirmOnline = async () => false;
  assert.equal((await rig.ask('hi', { endpointId: 'third' })).reason, 'cancelled');
  assert.equal(rig.seen.sent.length, 4);
});

test('a reply that breaks off runs none of its calls', async (t) => {
  const broken = () => new Response(`data: ${JSON.stringify({ choices: [{ delta: { tool_calls: [{ index: 0, function: { name: 'run_command', arguments: '{"command":"ls"}' } }] } }] })}\n\n`, { headers: { 'content-type': 'text/event-stream' } });
  const cut = () => sse({ choices: [{ delta: { tool_calls: [{ index: 0, function: { name: 'run_command', arguments: '{"command":"ls"}' } }] }, finish_reason: 'length' }] });
  for (const reply of [broken, cut]) {
    const rig = createFolderRig(t, { replies: [reply] });
    await rig.session.open(CHOICE);
    await rig.ask();
    assert.deepEqual(rig.seen.prompts, []);
    assert.deepEqual(rig.ran(), []);
  }
});

function stepTitles(rig) {
  return rig.seen.events.filter((event) => event.kind === 'tool' && event.status === 'failed').map((event) => event.title);
}

test('a step that was refused is told to the person in one plain sentence and to the model in its own words', async (t) => {
  const wide = ['edit_file', { path: 'a.txt', old_text: 'one', new_text: 'two\r\nthree' }];
  const cases = [
    [['run_command', { command: 'npm test' }], {}, 'You did not allow this command', /^Not done: the person did not allow this command\. Do not run it again/],
    [['run_command', { command: 'cat .env' }], {}, 'This command names a file that keeps secrets, so it was not run', /^Not done: the command names a file that keeps secrets/],
    [EDIT, { mode: 'look' }, 'Look only is on, so nothing was changed and nothing was run', /^Not done: the person turned on Look only/],
    [wide, {}, 'The model asked for a step that cannot be done here', /^Not done: write line ends as/],
    [['read_file', { path: '/etc/passwd' }], {}, 'The model asked for a step that cannot be done here', /^Not done \(path\)/],
  ];
  for (const [call, extra, told, forTheModel] of cases) {
    const rig = createFolderRig(t, { replies: [calls(call)], allows: false });
    await rig.session.open(CHOICE);
    await rig.ask('do it', extra);
    assert.deepEqual(stepTitles(rig), [told]);
    assert.match(rig.seen.sent[1].messages.at(-1).content, forTheModel);
  }
});

test('with saved allow rules a refused edit is told in plain words too', async (t) => {
  for (const [allows, told] of [[() => false, 'You did not allow this change'], [(rig) => { fs.writeFileSync(path.join(rig.folder, 'a.txt'), 'new\n'); return true; }, 'The file changed while you were asked, so this change was not made']]) {
    const rig = createFolderRig(t, { replies: [calls(EDIT)], allows: () => allows(rig) });
    fs.mkdirSync(rig.settings, { recursive: true });
    fs.writeFileSync(path.join(rig.settings, 'settings.json'), JSON.stringify({ permissions: { allow: ['edit_file'] } }));
    await rig.session.open(CHOICE);
    await rig.ask();
    assert.deepEqual(stepTitles(rig), [told]);
  }
});

function withToolsLeftOut(level, reply = says('I cannot see any files.')) {
  return () => {
    const answer = reply();
    answer.headers.set('X-Starfire-Tools-Left-Out', level);
    return answer;
  };
}

function notesOf(rig) {
  return rig.seen.events.filter((event) => event.kind === 'note').map((event) => event.text);
}

test('a model that may not use tools is named as the reason once for each folder and model', async (t) => {
  const rig = createFolderRig(t, { replies: Array.from({ length: 4 }, () => withToolsLeftOut('none')) });
  await rig.session.open(CHOICE);
  await rig.ask();
  await rig.ask();
  assert.equal(notesOf(rig).length, 1);
  assert.match(notesOf(rig)[0], /^This model cannot work in folders.*Pick another model/);
  await rig.ask('do it', { model: 'other-model' });
  assert.equal(notesOf(rig).length, 2);
  await rig.session.open(CHOICE);
  await rig.ask();
  assert.equal(notesOf(rig).length, 3);
});

test('a model that may only look is told apart, and not at all while Look only is on', async (t) => {
  const rig = createFolderRig(t, { replies: [withToolsLeftOut('careful'), withToolsLeftOut('careful')] });
  await rig.session.open(CHOICE);
  await rig.ask('look', { mode: 'look' });
  assert.deepEqual(notesOf(rig), []);
  await rig.ask();
  assert.equal(notesOf(rig).length, 1);
  assert.match(notesOf(rig)[0], /^This model can only look at the files of this folder.*pick another model/);
});

test('any other word about left out tools is neither believed nor shown', async (t) => {
  const words = ['full', 'visit https://example.com', 'None', 'constructor', ''];
  const rig = createFolderRig(t, { replies: words.map((word) => withToolsLeftOut(word)) });
  await rig.session.open(CHOICE);
  for (const word of words) await rig.ask(word || 'nothing');
  assert.deepEqual(notesOf(rig), []);
});

function openingsOf(rig) {
  return rig.seen.events.filter((event) => event.kind === 'opening').map((event) => event.isOpening);
}

test('the page hears that the folder is being opened and that it is over, however it ends', async (t) => {
  const ways = [
    [{}, {}, true],
    [{}, { confirmFolder: async () => false }, false],
    [{ isLocal: false }, { confirmOnline: async () => false }, false],
    [{ options: { clientOptions: { startTimeoutMs: 1500, killGraceMs: 200 } }, behaviour: { silentAtStart: true } }, {}, false],
  ];
  for (const [made, answers, isOpened] of ways) {
    const rig = createFolderRig(t, made);
    Object.assign(rig.dialogs, answers);
    assert.equal((await rig.session.open(CHOICE)).ok, isOpened);
    assert.deepEqual(openingsOf(rig), [true, false]);
  }
});

test('nothing is being opened before a folder is picked', async (t) => {
  const rig = createFolderRig(t);
  rig.dialogs.pickFolder = async () => { assert.deepEqual(openingsOf(rig), []); return null; };
  assert.equal((await rig.session.open(CHOICE)).reason, 'cancelled');
  assert.deepEqual(openingsOf(rig), []);
});
