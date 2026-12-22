const nodeFs = require('node:fs');
const nodePath = require('node:path');
const { createFolderGuard } = require('./folderGuard');

const NOTE_FILES = ['ARTY.md', 'AGENTS.md'];
const OWN_FOLDER = '.arty';
const SKILLS_FOLDER = `${OWN_FOLDER}/skills`;
const SKILL_FILE = 'SKILL.md';
const OWN_PLACE = /^\.arty[\\/]/i;
const OWN_SKILL = /^\.arty[\\/]skills[\\/][^\\/]+[\\/]SKILL\.md$/i;
const OWN_NOTE = /^\.arty[\\/](skills[\\/]|.*\.md$)/i;
const PROBLEMS = {
  outside: 'leads out of the folder through a link',
  secret: 'leads through a link to a file or folder whose name looks like it keeps secrets',
  unreadable: 'leads to nothing or cannot be read',
};
const UNCHECKABLE = 'leads to a place whose name starfire Desktop cannot check';

function isFolder(place, fs) {
  try {
    return fs.statSync(place).isDirectory();
  } catch (error) {
    return false;
  }
}

function problemText({ file, reason }) {
  return `${file} ${PROBLEMS[reason] || UNCHECKABLE}. ArtyCode would give what it says to the model as instructions, without asking. Put an ordinary file there, then open the folder again.`;
}

function createProjectNotes({ guard, fs = nodeFs }) {
  const watched = new Set(['.']);

  function relativeTo(place) {
    return nodePath.relative(guard.root, place) || '.';
  }

  function reasonAgainstReal(place) {
    const real = relativeTo(place);
    if (nodePath.isAbsolute(real)) return 'outside';
    if (OWN_SKILL.test(real)) return '';
    const checked = OWN_NOTE.test(real)
      ? createFolderGuard({ root: nodePath.join(guard.root, OWN_FOLDER), fs }).check(`./${real.replace(OWN_PLACE, '')}`)
      : guard.check(`./${real}`);
    return checked.ok ? '' : checked.reason;
  }

  function reasonAgainstNote(file) {
    const checked = guard.check(`./${file}`);
    if (checked.ok) return '';
    if (checked.reason !== 'secret') return checked.reason;
    try {
      return reasonAgainstReal(fs.realpathSync.native(nodePath.join(guard.root, file)));
    } catch (error) {
      return 'unreadable';
    }
  }

  function reasonAgainstSkill(file) {
    try {
      return reasonAgainstReal(fs.realpathSync.native(nodePath.join(guard.root, file)));
    } catch (error) {
      return ['ENOENT', 'ENOTDIR'].includes(error.code) ? '' : 'unreadable';
    }
  }

  function firstBad(files, reasonAgainst) {
    return files.map((file) => ({ file, reason: reasonAgainst(file) })).find(({ reason }) => reason !== '');
  }

  function badNoteIn(folder) {
    return firstBad(NOTE_FILES.map((name) => (folder === '.' ? name : `${folder}/${name}`)), reasonAgainstNote);
  }

  function badSkill() {
    let names;
    try {
      names = fs.readdirSync(nodePath.join(guard.root, SKILLS_FOLDER));
    } catch (error) {
      return ['ENOENT', 'ENOTDIR'].includes(error.code) ? undefined : { file: SKILLS_FOLDER, reason: 'unreadable' };
    }
    return firstBad(names.map((name) => `${SKILLS_FOLDER}/${name}/${SKILL_FILE}`), reasonAgainstSkill);
  }

  function foldersDownTo(place) {
    const parts = relativeTo(isFolder(place, fs) ? place : nodePath.dirname(place)).split(nodePath.sep);
    return parts.map((_, index) => parts.slice(0, index + 1).join('/'));
  }

  function enter(place) {
    const folders = foldersDownTo(place);
    const bad = folders.map(badNoteIn).find(Boolean);
    if (bad) return problemText(bad);
    folders.forEach((folder) => watched.add(folder));
    return '';
  }

  function problem() {
    const bad = [...watched].map(badNoteIn).find(Boolean) || badSkill();
    return bad ? problemText(bad) : '';
  }

  return { enter, problem };
}

module.exports = { createProjectNotes };
