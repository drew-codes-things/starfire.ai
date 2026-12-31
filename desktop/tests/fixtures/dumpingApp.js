const fs = require('node:fs');
const path = require('node:path');

const realRead = fs.readFileSync;
fs.readFileSync = (file, ...rest) => {
  const isDumping = file === `/proc/${process.ppid}/status` && fs.existsSync(path.join(process.cwd(), 'dumping'));
  return isDumping ? 'Name:\tstarfire\nCoreDumping:\t1\n' : realRead(file, ...rest);
};
