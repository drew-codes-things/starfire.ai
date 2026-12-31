const fs = require('node:fs');
const path = require('node:path');

const TIMERS = path.join(process.cwd(), 'timers');
for (const name of ['setTimeout', 'setInterval']) {
  const real = global[name];
  global[name] = (work, ms, ...rest) => {
    fs.appendFileSync(TIMERS, `${name} ${work.name || 'look'} ${ms}\n`);
    return real(work, ms, ...rest);
  };
}
