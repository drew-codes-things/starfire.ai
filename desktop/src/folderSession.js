const nodePath = require('node:path');
const { createFolderGuard, folderProblem } = require('./folderGuard');
const { createHelperClient } = require('./helperClient');
const { createModelRelay } = require('./modelRelay');
const { findHelper, hasSavedAllowRules, helperEnvironment, helperSettingsFolder, helperSettingsProblem, HELPER_ARGS } = require('./helperProgram');
const { hasUnusualLetters, helperMarkedPieces, plainText, shownPieces } = require('./shownText');
const { lineDiff } = require('./lineDiff');
const { currentFile, hasUnshownLineEnds, isStillAsShown, plannedText, usesWindowsLineEnds } = require('./shownEdit');
const { createProjectNotes } = require('./projectNotes');
const { restoredText, withoutMentions } = require('./standIns');
const { CHANGING_TOOLS, COMMAND_TOOL, LOOK_ONLY, NO_TO_EDIT, SAID_NO, SECRET_COMMAND } = require('./toolGate');

const STOP_GRACE_MS = 10000;
const QUIET_LIMIT_MS = 300000;
const QUIET_CHECK_MS = 5000;
const MAX_QUESTION_CHARS = 100000;
const MAX_TITLE_CHARS = 300;
const ALLOW_KIND = 'allow_once';
const REJECT_KIND = 'reject_once';
const PLAIN_RUN_TITLE = /^(Run|Start in the background): /;
const MODES = { ask: 'default', look: 'plan' };
const FORBIDDEN_LEAD = 'A permission rule';
const DONE_STATUSES = new Set(['completed', 'failed']);
const NO_DIFF = 'ArtyCode wanted to change a file but sent no change that can be shown, so the answer was no.';
const NOT_AS_SHOWN = 'A file is not what it was when ArtyCode worked out its change, so the change shown would not be the change made and the answer was no.';
const CHANGED_SINCE = 'Not done: the file changed after this change was worked out, so it was not made. The person did not refuse it. Read the file again, then make the change.';
const NOT_SHOWABLE = 'Not done: ArtyCode sent no change that could be shown to the person, so it was not made. The person did not refuse it. Try a smaller change.';
const MAY_NOT_ASK = 'ArtyCode has saved allow rules or hooks, so it may make this change without asking.';
const LINE_ENDS_REFUSED = 'Not done: write line ends as \\n only. A file that has Windows line ends keeps them by itself.';
const NOT_EXACT = 'Not done: this change could not be worked out exactly beforehand. old_text must be copied exactly from the file and be in it once (or set replace_all), write_file needs overwrite for a file that exists, and notebooks cannot be changed here.';
const CHANGED_MEANWHILE = 'Not done: the file changed while the person was asked. Read it again first.';
const TOLD_REFUSALS = new Map([
  [SAID_NO, 'You did not allow this command'],
  [NO_TO_EDIT, 'You did not allow this change'],
  [LOOK_ONLY, 'Look only is on, so nothing was changed and nothing was run'],
  [SECRET_COMMAND, 'This command names a file that keeps secrets, so it was not run'],
  [CHANGED_MEANWHILE, 'The file changed while you were asked, so this change was not made'],
]);
const TOLD_OTHER_REFUSAL = 'The model asked for a step that cannot be done here';
const TOLD_TOOLS_LEFT_OUT = {
  none: 'This model cannot work in folders, because starfire gives it no tools. Pick another model at the top of the page, such as one that passed the check under Settings > Connections.',
  careful: 'This model can only look at the files of this folder, not change them or run commands. For changes pick another model at the top of the page, such as one that passed the check under Settings > Connections.',
};
const WINDOWS_LINE_ENDS = 'This file has Windows line ends, and the lines written get them too.';
const SANDBOX_LEAD = 'Commands run in a sandbox:';
const SANDBOX_WAIT_MS = 500;
const IN_SANDBOX = "Commands run in ArtyCode's sandbox and can change files only in this folder.";
const NO_SANDBOX = 'There is no sandbox: a command you allow runs with all your rights. It can read, change and delete files outside this folder and use the network.';
const READS_SECRETS = 'A command you allow can read files that keep secrets, such as .env, and the model gets what it prints.';
const SERVER_READS = 'The starfire server you are connected to can read the ordinary files in this folder while it is open.';
const HUNG = 'ArtyCode stopped answering, so it was stopped.';

function refused(reason, error = '') {
  return { ok: false, reason, error };
}

function isModelChoice(choice) {
  return Boolean(choice) && [choice.endpointId, choice.model].every((name) => typeof name === 'string' && name !== '' && name.length <= 300);
}

function shownLines(text) {
  return text.split('\n').map((line) => shownPieces(line));
}

function shownDiff(diff) {
  return lineDiff(diff.oldText ?? null, diff.newText).map((line) => (line.kind === 'folded' ? line : { kind: line.kind, pieces: helperMarkedPieces(line.text) }));
}

function plannedDiff(before, after) {
  return lineDiff(before, after).map((line) => (line.kind === 'folded' ? line : { kind: line.kind, pieces: shownPieces(line.text, { keepsTabs: true }) }));
}

function lineEndNotes(before) {
  return usesWindowsLineEnds(before) ? [WINDOWS_LINE_ENDS] : [];
}

function folderNotes({ isSandboxed }) {
  return [isSandboxed ? IN_SANDBOX : NO_SANDBOX, READS_SECRETS, SERVER_READS];
}

function optionOf(options, kind) {
  const found = (Array.isArray(options) ? options : []).filter((option) => option && option.kind === kind && typeof option.optionId === 'string');
  return found.length === 1 ? found[0].optionId : null;
}

function createFolderSession({
  starfire, dialogs, prompts, emit, env = process.env, home, privateFolders = [], platform = process.platform, spawn,
  stopGraceMs = STOP_GRACE_MS, quietLimitMs = QUIET_LIMIT_MS, quietCheckMs = QUIET_CHECK_MS, clientOptions = {}, now = Date.now,
}) {
  let open = null;
  let isOpening = false;
  let generation = 0;
  const leaving = new Set();

  function isPlain(value, limit) {
    return typeof value === 'string' && value.trim() !== '' && value.length <= limit;
  }

  async function describe(choice) {
    const about = await starfire.describeModel(choice);
    return { isLocal: about.local === true, model: String(about.model || choice.model), connection: String(about.connection || ''), contextTokens: Number.isSafeInteger(about.context_tokens) ? about.context_tokens : 0 };
  }

  function onlineKey(choice, about) {
    return JSON.stringify([choice.endpointId, choice.model, about.model, about.connection]);
  }

  function mayUse(about, folder) {
    return about.isLocal ? true : dialogs.confirmOnline({ folder, model: plainText(about.model), connection: plainText(about.connection) });
  }

  function showTool(session, id, title, status) {
    emit({ kind: 'tool', id, title: plainText(title).slice(0, MAX_TITLE_CHARS), status });
    if (status === 'in_progress') session.runningTools.add(id);
    if (DONE_STATUSES.has(status)) session.runningTools.delete(id);
  }

  function showToolUpdate(session, update) {
    const id = String(update.toolCallId || '');
    const call = session.relay.callNamed(id);
    if (update.sessionUpdate === 'tool_call') session.titles.set(id, call && call.refusal ? TOLD_REFUSALS.get(call.refusal) || TOLD_OTHER_REFUSAL : String(update.title || 'Step'));
    if (typeof update.status !== 'string') return;
    if (DONE_STATUSES.has(update.status) && session.allowedEdit && session.allowedEdit.id === id) session.allowedEdit = null;
    const isForbidden = typeof update.rawOutput === 'string' && update.rawOutput.startsWith(FORBIDDEN_LEAD);
    const isRefused = DONE_STATUSES.has(update.status) && Boolean(call && call.refusal);
    showTool(session, id, session.titles.get(id) || 'Step', isForbidden || isRefused ? 'failed' : update.status);
  }

  function takeUpdate(session, update) {
    if (open !== session) return;
    if (update.sessionUpdate === 'agent_message_chunk' && update.content && typeof update.content.text === 'string') {
      if (session.isAsking) {
        emit({ kind: 'text', text: restoredText(update.content.text), ...(session.startsAnswer ? { startsAnswer: true } : {}) });
        session.startsAnswer = false;
      } else if (!session.isReady) session.notes.push(update.content.text);
    } else if (update.sessionUpdate === 'tool_call' || update.sessionUpdate === 'tool_call_update') {
      showToolUpdate(session, update);
    } else if (update.sessionUpdate === 'plan' && Array.isArray(update.entries)) {
      emit({ kind: 'plan', entries: update.entries.slice(0, 50).map((entry) => ({ text: plainText(entry.content || '').slice(0, MAX_TITLE_CHARS), status: String(entry.status || '') })) });
    }
  }

  async function askPerson(session, request) {
    if (open !== session || !session.isAsking || session.isStopping) return false;
    session.openPrompts += 1;
    emit({ kind: 'waiting', isWaiting: true });
    try {
      return (await prompts.ask({ folder: session.guard.root, model: session.modelName, ...request })) === true && open === session && session.isAsking && !session.isStopping;
    } finally {
      session.openPrompts -= 1;
      session.lastActivity = now();
      emit({ kind: 'waiting', isWaiting: session.openPrompts > 0 });
    }
  }

  function tellToolsLeftOut(session, level) {
    if (open !== session || (level === 'careful' && session.mode === MODES.look)) return;
    const told = JSON.stringify([session.choice.endpointId, session.choice.model, level]);
    if (session.toldLeftOut.has(told)) return;
    session.toldLeftOut.add(told);
    emit({ kind: 'note', text: TOLD_TOOLS_LEFT_OUT[level] });
  }

  async function approveCommand(session, { id, command, place, isBackground }) {
    const isAllowed = await askPerson(session, {
      kind: 'command', title: isBackground ? 'Run this command in the background?' : 'Run this command?',
      lines: shownLines(command), place, notes: folderNotes(session), hasUnusualLetters: hasUnusualLetters(command),
    });
    if (isAllowed) session.allowedCommands.set(id, command);
    return isAllowed;
  }

  async function approveEditBeforeRules(session, { name, args, place, target }) {
    const { isReadable, text: before } = currentFile(target);
    if (hasUnshownLineEnds(args, before)) return LINE_ENDS_REFUSED;
    if (!session.hasAllowRules) return true;
    const after = isReadable ? plannedText(name, args, before, { keepsMark: session.keepsMark }) : null;
    if (after === null) return NOT_EXACT;
    const isAllowed = await askPerson(session, {
      kind: 'edit', title: name === 'write_file' ? 'Write this file?' : 'Change this file?', place, diff: plannedDiff(before, after),
      question: shownLines(MAY_NOT_ASK), notes: lineEndNotes(before),
      hasNoVisibleChange: before === after, hasUnusualLetters: hasUnusualLetters(after),
    });
    if (!isAllowed) return false;
    return currentFile(target).text === before || CHANGED_MEANWHILE;
  }

  function changedFile(session, call, content) {
    const diffs = content.filter((part) => part && part.type === 'diff');
    if (diffs.length !== 1) return null;
    const [diff] = diffs;
    if (typeof diff.path !== 'string' || typeof diff.newText !== 'string' || (typeof diff.oldText !== 'string' && diff.oldText !== null && diff.oldText !== undefined)) return null;
    const shown = session.guard.check(diff.path);
    const asked = session.guard.check(call.args.path);
    return shown.ok && asked.ok && shown.real === asked.real ? { diff, relative: shown.relative, real: shown.real } : null;
  }

  function refuseUnasked(session, call, note, reason) {
    emit({ kind: 'note', text: note });
    session.relay.refuseLater(call, reason);
    return false;
  }

  async function allowsEdit(session, call, toolCall) {
    const change = changedFile(session, call, Array.isArray(toolCall.content) ? toolCall.content : []);
    if (!change) return refuseUnasked(session, toolCall.toolCallId, NO_DIFF, NOT_SHOWABLE);
    if (!isStillAsShown(change.diff, change.real)) return refuseUnasked(session, toolCall.toolCallId, NOT_AS_SHOWN, CHANGED_SINCE);
    const lines = shownDiff(change.diff);
    const isAllowed = await askPerson(session, {
      kind: 'edit', title: change.diff.oldText === null || change.diff.oldText === undefined ? 'Create this file?' : 'Change this file?',
      place: change.relative, diff: lines, question: shownLines(String(toolCall.title || '')), notes: lineEndNotes(currentFile(change.real).text),
      hasNoVisibleChange: !lines.some((line) => line.kind === 'added' || line.kind === 'removed'),
      hasUnusualLetters: hasUnusualLetters(change.diff.newText),
    });
    if (!isAllowed) return false;
    if (session.guard.check(call.args.path).real !== change.real || !isStillAsShown(change.diff, change.real)) {
      return refuseUnasked(session, toolCall.toolCallId, NOT_AS_SHOWN, CHANGED_SINCE);
    }
    session.allowedEdit = { id: toolCall.toolCallId, relative: change.relative };
    return true;
  }

  async function allowsCommand(session, call, toolCall) {
    const id = toolCall.toolCallId;
    const wasAllowed = session.allowedCommands.get(id) === call.args.command;
    session.allowedCommands.delete(id);
    if (wasAllowed && PLAIN_RUN_TITLE.test(String(toolCall.title || ''))) return true;
    return askPerson(session, {
      kind: 'command', title: 'ArtyCode asks once more about this command', lines: shownLines(call.args.command), place: session.guard.check(call.args.cwd || '.').relative, notes: folderNotes(session),
      question: shownLines(String(toolCall.title || '')), hasUnusualLetters: hasUnusualLetters(call.args.command),
    });
  }

  async function answerPermission(session, { toolCall, options }) {
    const yes = optionOf(options, ALLOW_KIND);
    const no = optionOf(options, REJECT_KIND);
    const call = toolCall && session.relay.callNamed(toolCall.toolCallId);
    if (!yes || !call || call.refusal) return no;
    if (CHANGING_TOOLS.has(call.name)) return (await allowsEdit(session, call, toolCall)) ? yes : no;
    if (call.name === COMMAND_TOOL) return (await allowsCommand(session, call, toolCall)) ? yes : no;
    return no;
  }

  function unfinishedEditNote(session) {
    return session.allowedEdit
      ? ` The change you allowed to ${plainText(session.allowedEdit.relative)} may or may not have been made. ArtyCode swaps whole files in, so the file is either the old one or the new one: check which.`
      : '';
  }

  function takeEnd(session, { reason, isCrash, detail }) {
    if (open !== session) return;
    const note = unfinishedEditNote(session);
    if (isCrash) session.failure = reason;
    if (isCrash && session.isReady) dialogs.reportCrash({ reason, detail, note });
    shutDown(session, 'crashed', `${reason}${note}`);
  }

  function shutDown(session, reason, error = '') {
    if (session.isClosed) return session.stopped;
    session.isClosed = true;
    if (open === session) {
      open = null;
      emit({ kind: 'closed', reason, error });
    }
    clearInterval(session.watch);
    clearTimeout(session.stopTimer);
    prompts.closeAll();
    session.relay.close();
    const stopped = session.client ? session.client.stop() : Promise.resolve();
    session.stopped = stopped;
    leaving.add(stopped);
    stopped.finally(() => leaving.delete(stopped));
    return stopped;
  }

  function watchForHang(session) {
    session.watch = setInterval(() => {
      const isBusyElsewhere = session.openPrompts > 0 || session.relay.isBusy() || session.runningTools.size > 0;
      if (!session.isAsking || isBusyElsewhere) {
        session.lastActivity = now();
        return;
      }
      if (now() - session.lastActivity > quietLimitMs) session.client.fail(HUNG);
    }, quietCheckMs);
    session.watch.unref();
  }

  function stickyNotes(session, guard) {
    const notes = createProjectNotes({ guard });
    return {
      enter: notes.enter,
      problem: () => {
        session.notesProblem = session.notesProblem || notes.problem();
        return session.notesProblem;
      },
    };
  }

  async function startSession(guard, choice, about) {
    const folder = guard.root;
    const session = {
      guard, choice, mode: MODES.ask, sentMode: MODES.ask, modelName: about.model, agreedOnline: new Set(about.isLocal ? [] : [onlineKey(choice, about)]),
      hasAllowRules: hasSavedAllowRules({ settingsFolder: helperSettingsFolder({ env, home, platform }), folder, platform }),
      isAsking: false, startsAnswer: false, isStopping: false, isReady: false, isClosed: false, isSandboxed: false, keepsMark: false, failure: '', notesProblem: '', openPrompts: 0, lastActivity: now(), notes: [], titles: new Map(),
      toldLeftOut: new Set(), runningTools: new Set(), allowedCommands: new Map(), allowedEdit: null, client: null, watch: null, stopTimer: null,
    };
    session.relay = createModelRelay({
      guard: session.guard,
      approveCommand: (request) => approveCommand(session, request),
      approveEdit: (request) => approveEditBeforeRules(session, request),
      isLookOnly: () => session.mode === MODES.look,
      notes: stickyNotes(session, guard),
      getChoice: () => (open === session && session.isAsking && !session.isStopping ? session.choice : null),
      complete: starfire.complete,
      onActivity: () => { session.lastActivity = now(); },
      onAnswer: () => { session.startsAnswer = true; },
      onToolsLeftOut: (level) => tellToolsLeftOut(session, level),
      onProblem: (text) => { if (open === session) emit({ kind: 'note', text: plainText(text) }); },
    });
    open = session;
    const relay = await session.relay.start();
    session.client = createHelperClient({
      ...clientOptions, platform, ...(spawn ? { spawn } : {}),
      command: findHelper({ env, home, folder: session.guard.root, platform }),
      args: HELPER_ARGS, cwd: home,
      env: helperEnvironment({ env, home, folder: session.guard.root, relay, contextTokens: about.contextTokens, platform }),
      onUpdate: (update) => takeUpdate(session, update),
      onPermission: (request) => answerPermission(session, request),
      onEnd: (end) => takeEnd(session, end),
      onActivity: () => { session.lastActivity = now(); },
    });
    const { keepsMark } = await session.client.start(session.guard.root);
    session.keepsMark = keepsMark;
    session.isSandboxed = await session.client.hasPrinted(SANDBOX_LEAD, SANDBOX_WAIT_MS);
    return session;
  }

  async function openPicked(choice) {
    const mine = generation;
    const wasDropped = () => mine !== generation;
    const folder = await dialogs.pickFolder();
    if (!folder || wasDropped()) return refused('cancelled');
    const problem = folderProblem({ folder, home, privateFolders: [...privateFolders, helperSettingsFolder({ env, home, platform })], platform });
    if (problem) return refused('folder', problem);
    if (!findHelper({ env, home, folder, platform })) {
      return refused(await dialogs.offerWithoutHelper(folder) ? 'viewer' : 'missing');
    }
    const settingsProblem = helperSettingsProblem({ settingsFolder: helperSettingsFolder({ env, home, platform }), platform });
    if (settingsProblem) return refused('settings', settingsProblem);
    emit({ kind: 'opening', isOpening: true });
    try {
      return await openPickedFolder(folder, choice, wasDropped);
    } finally {
      emit({ kind: 'opening', isOpening: false });
    }
  }

  async function openPickedFolder(folder, choice, wasDropped) {
    const guard = createFolderGuard({ root: folder, platform });
    const about = await describe(choice);
    if (wasDropped() || !(await mayUse(about, folder)) || wasDropped()) return refused('cancelled');
    const notesProblem = createProjectNotes({ guard }).problem();
    if (notesProblem) return refused('folder', plainText(notesProblem));
    const session = await startSession(guard, choice, about);
    const isAgreed = !wasDropped() && await dialogs.confirmFolder({ folder: session.guard.root, notes: folderNotes(session) });
    if (session.failure !== '') return refused('failed', plainText(session.failure));
    if (!isAgreed || wasDropped() || open !== session) {
      shutDown(session, 'closed');
      return refused('cancelled');
    }
    session.isReady = true;
    watchForHang(session);
    return { ok: true, folder: plainText(nodePath.basename(session.guard.root)), model: about.model, isLocal: about.isLocal, notes: session.notes.map(plainText) };
  }

  async function openFolder(choice) {
    if (!isModelChoice(choice)) return refused('model', 'Pick a model first.');
    if (isOpening) return refused('busy');
    isOpening = true;
    try {
      if (open) await shutDown(open, 'replaced');
      return await openPicked({ endpointId: choice.endpointId, model: choice.model });
    } catch (error) {
      const failed = open;
      if (failed) shutDown(failed, 'failed');
      return refused('failed', plainText(error.message));
    } finally {
      isOpening = false;
    }
  }

  async function useModel(session, choice) {
    if (choice.endpointId === session.choice.endpointId && choice.model === session.choice.model) return true;
    const about = await describe(choice);
    const key = onlineKey(choice, about);
    if (!session.agreedOnline.has(key) && !(await mayUse(about, session.guard.root))) return false;
    if (open !== session) return false;
    if (!about.isLocal) session.agreedOnline.add(key);
    session.choice = { endpointId: choice.endpointId, model: choice.model };
    session.modelName = about.model;
    return true;
  }

  async function ask({ text, endpointId, model, mode }) {
    const session = open;
    if (!session || !session.isReady) return refused('closed', 'No folder is open.');
    if (session.isAsking) return refused('busy', 'The folder is still working on the last question.');
    if (!isPlain(text, MAX_QUESTION_CHARS) || !Object.hasOwn(MODES, mode) || !isModelChoice({ endpointId, model })) return refused('bad_request', 'That question cannot be sent to the folder.');
    session.isAsking = true;
    session.isStopping = false;
    session.lastActivity = now();
    try {
      if (!(await useModel(session, { endpointId, model }))) return refused('cancelled', 'The question was not sent: this model is online and you did not agree.');
      if (session.sentMode !== MODES[mode]) await session.client.setMode(MODES[mode]);
      session.mode = MODES[mode];
      session.sentMode = MODES[mode];
      if (session.isStopping) return { ok: true, stopReason: 'cancelled' };
      return { ok: true, stopReason: await session.client.prompt(withoutMentions(text)) };
    } catch (error) {
      return refused('failed', plainText(error.message));
    } finally {
      session.isAsking = false;
      session.isStopping = false;
      session.runningTools.clear();
      session.allowedCommands.clear();
      session.allowedEdit = null;
      clearTimeout(session.stopTimer);
      session.relay.stopReplies();
      prompts.closeAll();
    }
  }

  function stopAsking() {
    const session = open;
    if (!session || !session.isAsking || session.isStopping) return { ok: true };
    session.isStopping = true;
    prompts.closeAll();
    session.client.cancel();
    session.relay.stopReplies();
    session.stopTimer = setTimeout(() => session.client.fail('ArtyCode did not stop when asked, so it was ended.'), stopGraceMs);
    return { ok: true };
  }

  async function close(reason = 'closed') {
    generation += 1;
    if (open) shutDown(open, reason);
    await Promise.all(leaving);
    return { ok: true };
  }

  return { open: openFolder, ask, stop: stopAsking, close, isOpen: () => open !== null || leaving.size > 0 };
}

module.exports = { createFolderSession };
