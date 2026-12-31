const nodeFs = require('node:fs');
const fs = require('node:fs/promises');
const { closeToOthers, PRIVATE_FOLDER_MODE, removeOwn } = require('./ownFolder');

function createArtyData({ folder }) {
  function exists() {
    return nodeFs.existsSync(folder);
  }

  async function prepare() {
    await fs.mkdir(folder, { recursive: true, mode: PRIVATE_FOLDER_MODE });
    if (!(await fs.lstat(folder)).isDirectory()) throw new Error(`${folder} is not a plain folder, so Arty was not set up.`);
    await closeToOthers(folder);
    return folder;
  }

  return { exists, prepare, remove: () => removeOwn(folder) };
}

module.exports = { createArtyData };
