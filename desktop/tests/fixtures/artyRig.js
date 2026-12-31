const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const STAND_IN = path.join(__dirname, 'standInArty.js');
const PATIENCE_MS = 10000;

function scratchFolder(t) {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'starfire-arty-'));
  t.after(() => fs.rmSync(folder, { recursive: true, force: true }));
  return folder;
}

async function until(check, what) {
  const giveUpAt = Date.now() + PATIENCE_MS;
  for (;;) {
    const value = await check();
    if (value) return value;
    if (Date.now() > giveUpAt) throw new Error(`Waited too long until ${what}.`);
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
}

function linesOf(logFile) {
  return fs.existsSync(logFile) ? fs.readFileSync(logFile, 'utf8').split('\n').filter(Boolean) : [];
}

function pidsIn(logFile) {
  return linesOf(logFile).filter((line) => line.startsWith('pid ')).map((line) => Number(line.slice(4)));
}

function messagesIn(logFile) {
  return linesOf(logFile).filter((line) => line.startsWith('{')).map((line) => JSON.parse(line));
}

function haveSay(logFile, lines) {
  fs.appendFileSync(`${logFile}.say`, lines.map((line) => `${typeof line === 'string' ? line : JSON.stringify(line)}\n`).join(''));
}

function isAlive(pid) {
  try {
    process.kill(pid, 0);
    return process.platform !== 'linux' || !/\) [ZX] /.test(fs.readFileSync(`/proc/${pid}/stat`, 'utf8'));
  } catch (error) {
    return false;
  }
}

module.exports = { haveSay, isAlive, linesOf, messagesIn, pidsIn, scratchFolder, STAND_IN, until };
