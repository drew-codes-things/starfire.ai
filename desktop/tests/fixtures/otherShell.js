const childProcess = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const OTHER_SHELL = path.join(process.cwd(), 'shell');
const realSpawn = childProcess.spawn;
childProcess.spawn = (file, args, options) => {
  if (file !== '/bin/sh') return realSpawn(file, args, options);
  return fs.existsSync(OTHER_SHELL) ? realSpawn(OTHER_SHELL, ['60'], options) : realSpawn('/nowhere/sh', args, options);
};
