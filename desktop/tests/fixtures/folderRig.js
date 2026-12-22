const childProcess = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { createFolderSession } = require('../../src/folderSession');
const { helperSettingsFolder } = require('../../src/helperProgram');

const CHOICE = { endpointId: 'home', model: 'little-model' };
const HELPER = path.join(__dirname, 'fakeHelper.js');
const IS_WINDOWS = process.platform === 'win32';
const HELPER_NAME = IS_WINDOWS ? 'arty-cli.exe' : 'arty-cli';

function startingWithNode(fake) {
  return (command, args, options) => (command === fake
    ? childProcess.spawn(process.execPath, [command, ...args], options)
    : childProcess.spawn(command, args, options));
}

function sse(...events) {
  const body = [...events.map((event) => `data: ${JSON.stringify(event)}\n\n`), 'data: [DONE]\n\n'].join('');
  return new Response(body, { headers: { 'content-type': 'text/event-stream' } });
}

function says(text) {
  return () => sse({ choices: [{ delta: { content: text } }] }, { choices: [{ delta: {}, finish_reason: 'stop' }] });
}

function calls(...wanted) {
  const pieces = wanted.map(([name, args], index) => ({ index, id: 'same-id', function: { name, arguments: typeof args === 'string' ? args : JSON.stringify(args) } }));
  return () => sse({ choices: [{ delta: { tool_calls: pieces } }] }, { choices: [{ delta: {}, finish_reason: 'tool_calls' }] });
}

function createFolderRig(t, { behaviour = {}, replies = [], isLocal = true, allows = true, options = {}, hasHelper = true } = {}) {
  const base = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'starfire-folder-')));
  const home = path.join(base, 'home');
  const bin = path.join(base, 'bin');
  const folder = path.join(base, 'project');
  [home, bin, folder].forEach((place) => fs.mkdirSync(place));
  fs.writeFileSync(path.join(home, 'behaviour.json'), JSON.stringify(behaviour));
  fs.writeFileSync(path.join(folder, 'a.txt'), 'one\n');
  fs.writeFileSync(path.join(folder, '.env'), 'KEY=made-up-value\n');
  const fake = path.join(bin, HELPER_NAME);
  if (hasHelper) fs.writeFileSync(fake, `#!${process.execPath}\nrequire(${JSON.stringify(HELPER)});\n`, { mode: 0o755 });
  const seen = { events: [], prompts: [], sent: [], online: [], opened: [], crashes: [], offers: [] };
  const left = [...replies];
  const dialogs = {
    pickFolder: async () => folder,
    confirmOnline: async (about) => { seen.online.push(about); return true; },
    confirmFolder: async (about) => { seen.opened.push(about); return true; },
    offerWithoutHelper: async (place) => { seen.offers.push(place); return false; },
    reportCrash: (crash) => seen.crashes.push(crash),
  };
  const prompts = {
    ask: async (request) => {
      seen.prompts.push(request);
      return typeof allows === 'function' ? allows(request) : allows;
    },
    closeAll: () => {},
  };
  const starfire = {
    describeModel: async (choice) => ({ local: isLocal, model: choice.model, connection: 'Home', context_tokens: 8192 }),
    complete: async (body, signal) => {
      seen.sent.push(body);
      const reply = left.shift() || says('finished');
      return reply(signal);
    },
  };
  const env = { PATH: bin, STARFIRE_SESSION: 'made-up-session', SOME_API_KEY: 'made-up-key', LANG: 'C.UTF-8', NODE_OPTIONS: '--no-warnings' };
  const session = createFolderSession({ starfire, dialogs, prompts, emit: (event) => seen.events.push(event), env, home, ...(IS_WINDOWS ? { spawn: startingWithNode(fake) } : {}), ...options });
  t.after(async () => {
    await session.close();
    fs.rmSync(base, { recursive: true, force: true });
  });
  const record = () => {
    const file = path.join(home, 'record.jsonl');
    return fs.existsSync(file) ? fs.readFileSync(file, 'utf8').trim().split('\n').map(JSON.parse) : [];
  };
  return {
    base, home, folder, seen, dialogs, prompts, starfire, session, record,
    settings: helperSettingsFolder({ env, home }),
    ran: () => record().filter((entry) => entry.ran).map((entry) => entry.ran),
    fileText: (name) => fs.readFileSync(path.join(folder, name), 'utf8'),
    ask: (text = 'do it', extra = {}) => session.ask({ text, mode: 'ask', ...CHOICE, ...extra }),
  };
}

module.exports = { createFolderRig, CHOICE, HELPER_NAME, says, calls, sse };
