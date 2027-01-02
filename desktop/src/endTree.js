const { spawn } = require('node:child_process');
const path = require('node:path');

function endTree(pid, onError) {
  const taskkill = path.win32.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'taskkill.exe');
  spawn(taskkill, ['/f', '/t', '/pid', String(pid)], { cwd: path.win32.dirname(taskkill), shell: false, windowsHide: true, stdio: 'ignore' }).on('error', onError);
}

module.exports = { endTree };
