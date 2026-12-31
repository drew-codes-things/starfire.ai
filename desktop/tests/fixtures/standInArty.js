const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');

const [logFile, ...habits] = process.argv.slice(2);
const has = (habit) => habits.includes(habit);
const log = (text) => fs.appendFileSync(logFile, `${text}\n`);
const say = (message) => process.stdout.write(`${JSON.stringify(message)}\n`);
const sayFile = `${logFile}.say`;
const SAY_EVERY_MS = 5;
const LETS_GO_AFTER_MS = 150;
const A_RIGHT_QUESTION = { type: 'ask', ask: 1, use: 'press', title: 'Type into Notes', words: 'Type "hello"\nPress Enter', until: 45, read: [] };
let unread = '';
let said = 0;
let setupsLeft = 2;

function whatIsWrong({ address, key, voice, data }) {
  if (typeof address !== 'string' || !address.startsWith('https://')) return 'address';
  if (typeof key !== 'string' || key === '' || (has('unset-first') && setupsLeft === 1) || has('unset-always')) return 'key';
  if (!/^[a-z]{2}_[a-z]+$/.test(voice)) return 'voice';
  return path.isAbsolute(data) && fs.statSync(data).isDirectory() && (process.platform === 'win32' || (fs.statSync(data).mode & 0o077) === 0) ? '' : 'data';
}

function takeSetup(message) {
  const { key, ...rest } = message;
  log(JSON.stringify({ ...rest, keyLength: key.length }));
  log(`key outside ${JSON.stringify([process.argv, process.env]).includes(key)}`);
  if (has('leaks-key')) {
    process.stderr.write(`could not use ${key}`, () => process.exit(4));
    return;
  }
  if (setupsLeft === 0 || has('version-1') || has('silent-setup')) return;
  setupsLeft -= 1;
  const why = whatIsWrong(message);
  if (!why) setupsLeft = 0;
  say(why ? { type: 'unset', why } : { type: 'set' });
}

function sayWhatIsAsked() {
  if (!fs.existsSync(sayFile)) return;
  const text = fs.readFileSync(sayFile, 'utf8').slice(said);
  const whole = text.slice(0, text.lastIndexOf('\n') + 1);
  said += whole.length;
  process.stdout.write(whole);
}

function answer(message) {
  if (message.type === 'setup') {
    takeSetup(message);
    return;
  }
  log(JSON.stringify(message.type === 'hello' ? { type: 'hello', secretLength: message.secret.length } : message));
  if (message.type === 'hello') log(`version ${message.version}`);
  if (message.type === 'hello' && has('leaves-version-2') && message.version !== 1) process.exit(5);
  if (message.type === 'hello') {
    say({ type: 'ready', ...(has('version-1') ? {} : { version: has('says-version-1') ? 1 : 2 }), proof: crypto.createHmac('sha256', has('wrong-proof') ? 'x' : message.secret).update('starfire-arty-parts:ready').digest('hex') });
    if (has('crashes')) process.exit(3);
  }
  if (message.type === 'ping' && !has('silent')) say({ type: 'pong' });
  if (message.type === 'allow' && has('asks')) say({ ...A_RIGHT_QUESTION, use: message.use, id: message.id });
  if (message.type === 'answer' && has('asks')) say({ type: 'told', kind: 'note', words: message.allowed ? 'It was allowed.' : 'It was not allowed.' });
  if (message.type === 'stop' && !has('deaf')) say({ type: 'stopped', use: message.use, id: message.id });
  if (message.type === 'allow' && message.mode === 'once' && has('quick')) say({ type: 'used', use: message.use, id: message.id });
}

log(`keeper ${process.ppid}`);
log(`pid ${process.pid}`);
log(`environment ${Object.keys(process.env).filter((name) => /^(ELECTRON_|PYTHONHOME$|PYTHONPATH$)/.test(name)).join(',')}`);
if (has('names-environment')) log(`names ${Object.keys(process.env).join(',')}`);
if (has('stubborn')) {
  process.on('SIGTERM', () => {});
  setInterval(() => {}, 1000);
  const helper = spawn(process.execPath, ['-e', 'process.on("SIGTERM", () => {}); setInterval(() => {}, 1000)'], { stdio: 'ignore' });
  log(`pid ${helper.pid}`);
}
if (has('holds-key')) {
  const helper = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { stdio: 'ignore' });
  log(`pid ${helper.pid}`);
  process.stdin.on('end', () => setTimeout(() => {
    log('key let go');
    process.exit(0);
  }, LETS_GO_AFTER_MS));
}
if (has('dies-in-a-press')) {
  spawn(process.execPath, ['-e', `setTimeout(() => fs.appendFileSync(process.argv[1], 'key let go\\n'), ${LETS_GO_AFTER_MS})`, logFile], { stdio: 'ignore' })
    .on('spawn', () => process.kill(process.pid, 'SIGKILL'));
}
if (has('scatters')) {
  const helper = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { stdio: 'ignore', detached: true });
  log(`pid ${helper.pid}`);
}
setInterval(sayWhatIsAsked, SAY_EVERY_MS).unref();
process.stdin.on('data', (chunk) => {
  unread += chunk;
  const lines = unread.split('\n');
  unread = lines.pop();
  lines.forEach((line) => answer(JSON.parse(line)));
});
