const { execFile } = require('node:child_process');
const os = require('node:os');
const { promisify } = require('node:util');

const ASK_MS = 2000;
const DESKTOPS_THAT_TELL = ['KDE', 'GNOME'];
const NOT_TOLD = 'This desktop may not tell starfire when the screen is locked, and then a use goes on behind the lock. Stop it yourself before you lock the screen.';

async function runLoginctl(args) {
  return (await promisify(execFile)('loginctl', args, { timeout: ASK_MS })).stdout;
}

function createSessionCheck({ platform = process.platform, env = process.env, run = runLoginctl } = {}) {
  let session = env.XDG_SESSION_ID || '';
  const isKnownToTell = platform !== 'linux' || String(env.XDG_CURRENT_DESKTOP).split(':').some((name) => DESKTOPS_THAT_TELL.includes(name));
  let hasComplained = false;
  let hasAnswer = true;

  async function readSession() {
    if (!session) session = (await run(['show-user', String(os.userInfo().uid), '--property=Display', '--value'])).trim();
    return run(['show-session', session, '--property=Active', '--property=LockedHint']);
  }

  async function isSessionAway() {
    if (platform !== 'linux') return false;
    try {
      const answer = await readSession();
      hasAnswer = true;
      return /^(Active=no|LockedHint=yes)$/m.test(answer);
    } catch (error) {
      hasAnswer = false;
      if (!hasComplained) console.error(`Whether the screen is locked could not be read: ${error.message}`);
      hasComplained = true;
      return false;
    }
  }

  return Object.assign(isSessionAway, { tellsLock: () => isKnownToTell && hasAnswer });
}

module.exports = { createSessionCheck, NOT_TOLD };
