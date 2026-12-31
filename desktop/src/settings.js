const fs = require('node:fs');
const path = require('node:path');
const { normalizeAddress } = require('./address');
const { DEFAULT_SHORTCUT, parseAccelerator } = require('./shortcut');

const DEFAULT_SETTINGS = Object.freeze({
  address: '',
  allowInsecure: false,
  shortcut: DEFAULT_SHORTCUT,
  startWithSystem: false,
  notifications: true,
  closeToTray: true,
  artyLink: false,
  artyAutoLink: true,
  artyLinkTurnedOff: false,
  artyLinkedByItself: false,
  artyToken: '',
  artyPort: 8765,
  updateNotice: true,
  artyParts: false,
  artyAddress: '',
  artyVoice: 'bm_george',
  artyTold: true,
});
const BOOLEAN_KEYS = ['allowInsecure', 'startWithSystem', 'notifications', 'closeToTray', 'artyLink', 'artyAutoLink', 'artyLinkTurnedOff', 'artyLinkedByItself', 'updateNotice', 'artyParts', 'artyTold'];
const LOCKED_KEYS = ['artyToken', 'artyPort', 'artyLinkTurnedOff', 'artyLinkedByItself', 'artyParts', 'artyAddress', 'artyVoice', 'artyTold'];
const ARTY_TOKEN_FORMAT = /^[A-Za-z0-9_-]{20,200}$/;
const ARTY_VOICE_FORMAT = /^[a-z]{2}_[a-z]{1,30}$/;
const MIN_ARTY_PORT = 1024;
const MAX_ARTY_PORT = 65535;
const PRIVATE_FILE_MODE = 0o600;

function isArtyToken(value) {
  return typeof value === 'string' && ARTY_TOKEN_FORMAT.test(value);
}

function isArtyPort(value) {
  return Number.isInteger(value) && value >= MIN_ARTY_PORT && value <= MAX_ARTY_PORT;
}

function isArtyVoice(value) {
  return typeof value === 'string' && ARTY_VOICE_FORMAT.test(value);
}

function booleanOrDefault(value, key) {
  return typeof value === 'boolean' ? value : DEFAULT_SETTINGS[key];
}

function normalizeStored(raw) {
  const source = raw !== null && typeof raw === 'object' && !Array.isArray(raw) ? raw : {};
  const settings = { ...DEFAULT_SETTINGS };
  for (const key of BOOLEAN_KEYS) settings[key] = booleanOrDefault(source[key], key);
  const shortcut = parseAccelerator(source.shortcut);
  if (shortcut.ok) settings.shortcut = shortcut.accelerator;
  if (isArtyToken(source.artyToken)) settings.artyToken = source.artyToken;
  if (isArtyPort(source.artyPort)) settings.artyPort = source.artyPort;
  if (isArtyVoice(source.artyVoice)) settings.artyVoice = source.artyVoice;
  const artyAddress = normalizeAddress(source.artyAddress);
  if (artyAddress.ok) settings.artyAddress = artyAddress.origin;
  if (typeof source.address === 'string' && source.address !== '') {
    const address = normalizeAddress(source.address, { allowInsecure: settings.allowInsecure });
    if (address.ok) settings.address = address.origin;
  }
  return settings;
}

function loadSettings(file) {
  let text;
  try {
    text = fs.readFileSync(file, 'utf8');
  } catch (error) {
    if (error.code === 'ENOENT') return { settings: { ...DEFAULT_SETTINGS }, warning: null };
    return { settings: { ...DEFAULT_SETTINGS }, warning: `Could not read the config file (${error.message}); using the defaults.` };
  }
  try {
    return { settings: normalizeStored(JSON.parse(text)), warning: null };
  } catch (error) {
    return { settings: { ...DEFAULT_SETTINGS }, warning: `The config file is not valid (${error.message}); using the defaults.` };
  }
}

function saveSettings(file, settings) {
  const temporary = `${file}.${process.pid}.tmp`;
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.rmSync(temporary, { force: true });
  fs.writeFileSync(temporary, `${JSON.stringify(settings, null, 2)}\n`, { mode: PRIVATE_FILE_MODE, flag: 'wx' });
  fs.renameSync(temporary, file);
}

function refuse(error) {
  return { ok: false, error };
}

function applySettingsPatch(current, patch) {
  if (patch === null || typeof patch !== 'object' || Array.isArray(patch)) return refuse('Nothing to change.');
  const unknown = Object.keys(patch).filter((key) => !(key in DEFAULT_SETTINGS));
  if (unknown.length > 0) return refuse(`Unknown setting: ${unknown.join(', ')}.`);
  const locked = Object.keys(patch).filter((key) => LOCKED_KEYS.includes(key));
  if (locked.length > 0) return refuse(`${locked.join(', ')} cannot be changed from here.`);
  const merged = { ...current };
  for (const key of BOOLEAN_KEYS) {
    if (!(key in patch)) continue;
    if (typeof patch[key] !== 'boolean') return refuse(`${key} must be on or off.`);
    merged[key] = patch[key];
  }
  if ('artyLink' in patch) merged.artyLinkTurnedOff = !patch.artyLink;
  if ('shortcut' in patch) {
    const shortcut = parseAccelerator(patch.shortcut);
    if (!shortcut.ok) return refuse(`Shortcut: ${shortcut.error}`);
    merged.shortcut = shortcut.accelerator;
  }
  if ('address' in patch && typeof patch.address !== 'string') return refuse('The address must be text.');
  if ('address' in patch) merged.address = patch.address.trim();
  if (merged.address !== '') {
    const address = normalizeAddress(merged.address, { allowInsecure: merged.allowInsecure });
    if (!address.ok) return refuse(address.error);
    merged.address = address.origin;
  }
  return { ok: true, settings: merged };
}

function publicSettings(settings) {
  const { artyToken, ...shown } = settings;
  return { ...shown, artyPaired: artyToken !== '' };
}

function withArtyChoice(current, { address, voice }) {
  const checked = normalizeAddress(address);
  if (typeof address === 'string' && /^\s*http:/i.test(address)) return refuse('Arty needs an https address.');
  if (!checked.ok) return checked;
  if (!isArtyVoice(voice)) return refuse('A voice has a name such as bm_george.');
  return { ok: true, settings: { ...current, artyAddress: checked.origin, artyVoice: voice } };
}

function withArtyToken(current, token, { byItself = false } = {}) {
  if (token !== '' && !isArtyToken(token)) return refuse('That does not look like a token from Arty Desktop.');
  if (token === '') return { ok: true, settings: { ...current, artyToken: '', artyLinkedByItself: false, artyAutoLink: false } };
  if (byItself === true) return { ok: true, settings: { ...current, artyToken: token, artyLinkedByItself: true, artyLink: true } };
  return { ok: true, settings: { ...current, artyToken: token, artyLinkedByItself: false } };
}

module.exports = { isArtyToken, isArtyVoice, DEFAULT_SETTINGS, loadSettings, saveSettings, applySettingsPatch, publicSettings, withArtyChoice, withArtyToken };
