const nodeFs = require('node:fs');
const nodePath = require('node:path');
const { hasHiddenCharacters } = require('./shownText');

const MAX_PATH_CHARS = 4096;
const SECRET_FOLDERS = new Set(['.ssh', '.gnupg', '.aws', '.azure', '.kube', '.docker', '.password-store', '.arty', 'keyrings']);
const SECRET_NAMES = [
  /^\.env([^a-z].*)?$/, /^\.envrc([^a-z].*)?$/, /\.env$/, /^id_(rsa|dsa|ecdsa|ed25519)/, /^credentials/, /\.secrets?$/, /^secrets?(\..*)?$/, /\.secret\./,
  /^\.netrc$/, /^_netrc$/, /^\.git-credentials$/, /^\.npmrc$/, /^\.pypirc$/, /^\.pgpass$/, /^\.htpasswd$/, /^\.dockercfg$/,
  /^\.vault-token$/, /^adbkey$/, /^\.arty-android\.properties$/, /^\.[a-z_]+_history$/, /^fish_history$/,
  /\.(pem|key|p12|pfx|jks|keystore|kdbx|ovpn|tfstate|token)$/, /\.tfstate\.backup$/, /^token(\.(?!(py|[cm]?[jt]sx?|go|rs|java|kt|rb|php|c|h|cc|cpp|hpp|cs|swift|md|css|html)$).*)?$/, /key\.json$/, /^auth\.json$/,
  /^cookies?\.txt$/, /^passw(or)?ds?$/, /^kubeconfig$/, /^service-account\.json$/,
];
const BACKUP_ENDING = /([~#]|\.(bak|backup|copy|old|orig|save|sw[a-p]))$/;
const EDITOR_COPY_START = /^(\.?#|\.(?=.*\.sw[a-p]$))/;
const PLAIN_WORD = /^[a-z]+$/i;
const CODE_WORDS = new Set(['process.env', 'import.meta.env', 'meta.env', 'os.env']);
const DRIVE = /^[A-Za-z]:/;
const DRIVE_ROOTED = /^[A-Za-z]:[\\/]/;
const SHORT_NAME = /~\d/;
const DEVICE_NAME = /^(con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³])(\..*)?$/i;
const TRAILING_DOT_OR_SPACE = /[. ]$/;
const SEPARATORS = /[\\/]+/;
const COMMAND_WORDS = /[\s"'`|&;<>()=:,\\/{}[\]]+/;
const REASONS = {
  shape: 'That is not a path starfire Desktop can check.',
  hidden: 'That path has hidden characters in it.',
  outside: 'That is outside the folder you picked.',
  secret: 'That looks like a file or folder that keeps secrets, so it is never opened.',
  windows: 'That is not a plain Windows path.',
  unreadable: 'That path could not be checked.',
};

function refusal(reason) {
  return { ok: false, reason, message: REASONS[reason] };
}

function partsOf(text) {
  return text.split(SEPARATORS).filter((part) => part !== '' && part !== '.');
}

function isSecretFolder(name) {
  return SECRET_FOLDERS.has(name.normalize('NFKC').toLowerCase());
}

function originalName(name) {
  const shorter = name.replace(BACKUP_ENDING, '');
  return shorter === name ? name : originalName(shorter);
}

function isSecretName(name) {
  const plain = name.normalize('NFKC').toLowerCase().trim();
  return [plain, originalName(plain), originalName(plain.replace(EDITOR_COPY_START, ''))]
    .some((wanted) => isSecretFolder(wanted) || SECRET_NAMES.some((pattern) => pattern.test(wanted)));
}

function isPlainEnvFile(target, fs) {
  const name = originalName(nodePath.win32.basename(target).normalize('NFKC').toLowerCase());
  if (name !== 'env') return false;
  try {
    return !fs.statSync(target).isDirectory();
  } catch (error) {
    return true;
  }
}

function namesASecret(text) {
  return partsOf(text).some(isSecretName);
}

function commandNamesASecret(command) {
  return command.split(COMMAND_WORDS).some((word) => !PLAIN_WORD.test(word) && !CODE_WORDS.has(word) && isSecretName(word));
}

function isPlainWindowsPath(text) {
  if (/^[\\/]{2}/.test(text)) return false;
  if (DRIVE.test(text) && !DRIVE_ROOTED.test(text)) return false;
  const rest = text.replace(DRIVE, '');
  if (rest.includes(':')) return false;
  return partsOf(rest).every((part) => !DEVICE_NAME.test(part) && !SHORT_NAME.test(part) && !TRAILING_DOT_OR_SPACE.test(part));
}

function isMissing(error) {
  return error.code === 'ENOENT';
}

function createFolderGuard({ root, platform = process.platform, path = platform === 'win32' ? nodePath.win32 : nodePath, fs = nodeFs }) {
  const isWindows = platform === 'win32';
  const realRoot = fs.realpathSync.native(root);

  function isInside(target) {
    const between = path.relative(realRoot, target);
    return between === '' || (!path.isAbsolute(between) && between !== '..' && !between.startsWith(`..${path.sep}`));
  }

  function realTarget(target) {
    const missing = [];
    let current = target;
    for (;;) {
      try {
        return path.join(fs.realpathSync.native(current), ...missing);
      } catch (error) {
        if (!isMissing(error) || isDanglingLink(current)) return null;
      }
      const parent = path.dirname(current);
      if (parent === current) return null;
      missing.unshift(path.basename(current));
      current = parent;
    }
  }

  function isDanglingLink(target) {
    try {
      fs.lstatSync(target);
      return true;
    } catch (error) {
      return !isMissing(error);
    }
  }

  function shapeProblem(text) {
    if (typeof text !== 'string' || text === '' || text.length > MAX_PATH_CHARS || text !== text.trim()) return 'shape';
    if (hasHiddenCharacters(text)) return 'hidden';
    if (/^['"@]/.test(text) || /^file:/i.test(text)) return 'shape';
    if (text.startsWith('~') || partsOf(text).includes('..')) return 'outside';
    if (isWindows && !isPlainWindowsPath(text)) return 'windows';
    return '';
  }

  function check(text) {
    const problem = shapeProblem(text);
    if (problem) return refusal(problem);
    const target = path.resolve(realRoot, text);
    if (!isInside(target) && !path.isAbsolute(text)) return refusal('outside');
    const real = realTarget(target);
    if (real === null) return refusal('unreadable');
    if (!isInside(real)) return refusal('outside');
    const relative = path.relative(realRoot, real);
    const written = isInside(target) ? path.relative(realRoot, target) : '';
    if (namesASecret(relative) || namesASecret(written) || [real, target].some((place) => isPlainEnvFile(place, fs))) return refusal('secret');
    return { ok: true, real, relative: relative === '' ? '.' : relative.split(path.sep).join('/') };
  }

  function checkPattern(text) {
    if (typeof text !== 'string' || text === '' || text.length > MAX_PATH_CHARS) return refusal('shape');
    if (hasHiddenCharacters(text)) return refusal('hidden');
    if (text.startsWith('~') || path.isAbsolute(text) || nodePath.posix.isAbsolute(text) || DRIVE.test(text)) return refusal('outside');
    const parts = partsOf(text);
    if (parts.includes('..')) return refusal('outside');
    const firstWildcard = parts.findIndex((part) => /[*?[]/.test(part));
    const fixed = (firstWildcard < 0 ? parts : parts.slice(0, firstWildcard)).join('/');
    return fixed === '' ? { ok: true } : check(fixed);
  }

  return { root: realRoot, check, checkPattern };
}

function isSameOrInside(path, folder, target) {
  const between = path.relative(folder, target);
  return between === '' || (!path.isAbsolute(between) && between !== '..' && !between.startsWith(`..${path.sep}`));
}

function folderProblem({ folder, home, privateFolders = [], platform = process.platform, path = platform === 'win32' ? nodePath.win32 : nodePath, fs = nodeFs }) {
  const realOf = (target) => {
    try {
      return fs.realpathSync.native(target);
    } catch (error) {
      if (isMissing(error)) return target;
      throw error;
    }
  };
  if (platform === 'win32' && (!DRIVE_ROOTED.test(folder) || !isPlainWindowsPath(folder))) return 'Pick a folder on a normal drive of this computer.';
  const real = realOf(folder);
  if (platform === 'win32' && !DRIVE_ROOTED.test(real)) return 'Pick a folder on a normal drive of this computer.';
  if (real === path.parse(real).root) return 'That is the whole drive. Pick the folder of one project.';
  if (isSameOrInside(path, real, realOf(home))) return 'That is your whole home folder. Pick the folder of one project.';
  if (partsOf(real).some(isSecretFolder)) return 'That folder keeps keys or sign-ins. Pick the folder of one project.';
  const isPrivate = privateFolders.map(realOf).some((kept) => isSameOrInside(path, real, kept) || isSameOrInside(path, kept, real));
  return isPrivate ? 'That folder keeps the settings of starfire or ArtyCode. Pick the folder of one project.' : '';
}

module.exports = { createFolderGuard, folderProblem, isSecretName, commandNamesASecret };
