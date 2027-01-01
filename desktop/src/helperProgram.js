const nodeFs = require('node:fs');
const nodePath = require('node:path');

const PROGRAM = 'arty-cli';
const WINDOWS_PROGRAM = 'arty-cli.exe';
const OUTSIDE_SERVER = 'outside';
const MAX_CONFIG_BYTES = 1024 * 1024;
const PASSED_NAMES = [
  'HOME', 'USER', 'LOGNAME', 'SHELL', 'LANG', 'LANGUAGE', 'TZ', 'TMPDIR', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME',
  'XDG_DATA_HOME', 'XDG_RUNTIME_DIR',
];
const WINDOWS_NAMES = [
  'SystemRoot', 'SystemDrive', 'windir', 'ComSpec', 'PATHEXT', 'TEMP', 'TMP', 'USERPROFILE', 'USERNAME', 'HOMEDRIVE', 'HOMEPATH', 'APPDATA',
  'LOCALAPPDATA', 'ProgramData', 'ProgramFiles', 'ProgramFiles(x86)', 'PROCESSOR_ARCHITECTURE', 'NUMBER_OF_PROCESSORS', 'ARTY_CLI_HOME',
];
const LOCALE_NAME = /^LC_[A-Z]+$/;
const HELPER_MODEL = 'outside/outside/starfire';
const HELPER_ARGS = ['acp', '--permission-mode', 'default', '--sandbox', '--model', HELPER_MODEL];

function valueNamed(env, wanted, isWindows) {
  if (!isWindows) return env[wanted];
  const found = Object.keys(env).find((name) => name.toLowerCase() === wanted.toLowerCase());
  return found === undefined ? undefined : env[found];
}

function contextFor(platform) {
  const isWindows = platform === 'win32';
  return { isWindows, path: isWindows ? nodePath.win32 : nodePath.posix };
}

function isInside(path, folder, target) {
  const between = path.relative(folder, target);
  return between === '' || (!path.isAbsolute(between) && between !== '..' && !between.startsWith(`..${path.sep}`));
}

function searchFolders({ env, home, platform, unwanted = [] }) {
  const { isWindows, path } = contextFor(platform);
  const appFolder = env.APPDIR;
  const listed = String(valueNamed(env, 'PATH', isWindows) || '').split(path.delimiter);
  const own = isWindows ? [] : [path.join(home, '.local', 'bin')];
  const avoided = [...unwanted, ...(appFolder ? [appFolder] : [])];
  return [...new Set([...listed, ...own])]
    .filter((folder) => folder !== '' && path.isAbsolute(folder))
    .filter((folder) => !avoided.some((place) => isInside(path, place, folder)));
}

function installedPrograms({ env, platform }) {
  const { isWindows, path } = contextFor(platform);
  if (!isWindows) return [];
  const local = valueNamed(env, 'LOCALAPPDATA', true);
  const home = valueNamed(env, 'ARTY_CLI_HOME', true) || (local ? path.join(local, 'arty-cli') : '');
  return home && path.isAbsolute(home) ? [path.join(home, 'venv', 'Scripts', WINDOWS_PROGRAM)] : [];
}

function homePrograms({ home, platform }) {
  const { isWindows, path } = contextFor(platform);
  return isWindows && path.isAbsolute(home) ? [path.join(home, '.local', 'bin', WINDOWS_PROGRAM)] : [];
}

function findHelper({ env, home, folder, platform = process.platform, fs = nodeFs }) {
  const { isWindows, path } = contextFor(platform);
  const places = searchFolders({ env, home, platform }).map((place) => path.join(place, isWindows ? WINDOWS_PROGRAM : PROGRAM));
  for (const candidate of [...installedPrograms({ env, platform }), ...places, ...homePrograms({ home, platform })]) {
    try {
      const real = fs.realpathSync.native(candidate);
      if (!fs.statSync(real).isFile() || isInside(path, folder, real) || isInside(path, folder, candidate)) continue;
      if (!isWindows) fs.accessSync(real, nodeFs.constants.X_OK);
      return candidate;
    } catch (error) {
      continue;
    }
  }
  return '';
}

function helperEnvironment({ env, home, folder, relay, contextTokens, platform = process.platform }) {
  const { isWindows, path } = contextFor(platform);
  const kept = {};
  for (const name of [...PASSED_NAMES, ...(isWindows ? WINDOWS_NAMES : [])]) {
    const value = valueNamed(env, name, isWindows);
    if (typeof value === 'string' && value !== '') kept[name] = value;
  }
  for (const [name, value] of Object.entries(env)) {
    if (LOCALE_NAME.test(name)) kept[name] = value;
  }
  kept.PATH = searchFolders({ env, home, platform, unwanted: [folder] }).join(path.delimiter);
  if (!isWindows) kept.HOME = home;
  return {
    ...kept,
    PYTHONUTF8: '1',
    ARTY_OUTSIDE_URL: relay.url,
    ARTY_OUTSIDE_KEY: relay.key,
    ARTY_OUTSIDE_PROTOCOL: 'openai',
    ARTY_CLI_MODEL: HELPER_MODEL,
    ARTY_CLI_PLAN_MODEL: HELPER_MODEL,
    ARTY_CLI_BUILD_MODEL: HELPER_MODEL,
    ARTY_CLI_UPDATE_NOTICE: 'off',
    ...(contextTokens ? { ARTY_CLI_CONTEXT_TOKENS: String(contextTokens) } : {}),
  };
}

function helperSettingsFolder({ env, home, platform = process.platform }) {
  const { isWindows, path } = contextFor(platform);
  const base = valueNamed(env, isWindows ? 'APPDATA' : 'XDG_CONFIG_HOME', isWindows);
  if (base && path.isAbsolute(base)) return path.join(base, PROGRAM);
  return isWindows ? path.join(home, 'AppData', 'Roaming', PROGRAM) : path.join(home, '.config', PROGRAM);
}

function helperSettingsProblem({ settingsFolder, platform = process.platform, fs = nodeFs }) {
  const file = contextFor(platform).path.join(settingsFolder, 'config.json');
  const unreadable = `ArtyCode's own settings file could not be checked (${file}). Fix it, then open the folder again.`;
  let names;
  try {
    if (fs.statSync(file).size > MAX_CONFIG_BYTES) return unreadable;
    const servers = JSON.parse(fs.readFileSync(file, 'utf8')).remote_servers;
    names = (Array.isArray(servers) ? servers : []).map((server) => server && server.name);
  } catch (error) {
    return error.code === 'ENOENT' ? '' : unreadable;
  }
  return names.includes(OUTSIDE_SERVER)
    ? 'ArtyCode has a saved model server called "outside". It would be used instead of starfire, so the folder was not opened. Rename that server in ArtyCode, then try again.'
    : '';
}

function maySkipQuestions(file, fs) {
  try {
    const { permissions, hooks } = JSON.parse(fs.readFileSync(file, 'utf8'));
    const { allow = [], rules = [] } = permissions || {};
    return Object.keys(hooks || {}).length > 0 || allow.length > 0 || rules.some((rule) => rule.do === 'allow');
  } catch (error) {
    return error.code !== 'ENOENT';
  }
}

function hasSavedAllowRules({ settingsFolder, folder, platform = process.platform, fs = nodeFs }) {
  const { path } = contextFor(platform);
  return [path.join(settingsFolder, 'settings.json'), path.join(folder, '.arty', 'settings.json')].some((file) => maySkipQuestions(file, fs));
}

module.exports = { findHelper, hasSavedAllowRules, helperEnvironment, helperSettingsFolder, helperSettingsProblem, HELPER_ARGS };
