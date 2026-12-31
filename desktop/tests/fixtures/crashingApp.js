const { spawn } = require('node:child_process');
const path = require('node:path');
const { createArtyProgram } = require('../../src/artyProgram');
const { openRunGroup } = require('../../src/runGroup');
const { STAND_IN } = require('./artyRig');

const [logFile, folder, graceText = '200', habit = 'stubborn', way = ''] = process.argv.slice(2);
const command = { program: process.execPath, args: [STAND_IN, logFile, habit], cwd: folder };
const program = createArtyProgram({
  getCommand: () => (way === 'on-its-own' ? { ...command, program: 'setsid', args: [command.program, ...command.args] } : command),
  isOldArtyRunning: async () => false,
  openGroup: way === 'on-its-own' ? () => null : openRunGroup,
  spawn: (file, args, options) => spawn(file, ['--require', path.join(__dirname, 'keeperTimers.js'), ...args], options),
  timings: { graceMs: Number(graceText) },
});
program.start();
