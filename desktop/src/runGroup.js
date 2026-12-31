const { randomUUID } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const CGROUPS = '/sys/fs/cgroup';
const OWN_CGROUP = /^0::(\/.*)$/m;
const NOT_ALLOWED_HERE = ['EACCES', 'EPERM', 'EROFS', 'ENOENT'];
const HAS_PROCESSES = /^populated 1$/m;

function openRunGroup({ platform = process.platform } = {}) {
  if (platform !== 'linux') return null;
  try {
    const own = fs.readFileSync('/proc/self/cgroup', 'utf8').match(OWN_CGROUP);
    if (!own) return null;
    const folder = path.join(CGROUPS, own[1], `starfire-arty-${randomUUID()}`);
    fs.mkdirSync(folder);
    if (fs.existsSync(path.join(folder, 'cgroup.kill'))) return folder;
    fs.rmdirSync(folder);
    return null;
  } catch (error) {
    if (!NOT_ALLOWED_HERE.includes(error.code)) console.error(`Arty gets no cgroup of its own: ${error.message}`);
    return null;
  }
}

function tryOn(folder, work) {
  try {
    return work();
  } catch (error) {
    if (fs.existsSync(folder)) console.error(`The cgroup of Arty could not be used: ${error.message}`);
    return false;
  }
}

function joinRunGroup(folder) {
  tryOn(folder, () => fs.writeFileSync(path.join(folder, 'cgroup.procs'), String(process.pid)));
}

function endRunGroup(folder) {
  tryOn(folder, () => fs.writeFileSync(path.join(folder, 'cgroup.kill'), '1'));
}

function isRunGroupLeft(folder) {
  return tryOn(folder, () => HAS_PROCESSES.test(fs.readFileSync(path.join(folder, 'cgroup.events'), 'utf8')));
}

function closeRunGroup(folder) {
  tryOn(folder, () => fs.rmdirSync(folder));
}

module.exports = { closeRunGroup, endRunGroup, isRunGroupLeft, joinRunGroup, openRunGroup };
