const fs = require('node:fs');
const path = require('node:path');

const TIMERS = path.join(process.cwd(), 'timers');
for (const name of ['setTimeout', 'setInterval']) {
  const real = global[name];
  global[name] = (work, ms, ...rest) => {
    const timer = `${name} ${work.name || 'look'} ${ms}`;
    fs.appendFileSync(TIMERS, `${timer}\n`);
    return real((...given) => {
      fs.appendFileSync(TIMERS, `fired ${timer}\n`);
      work(...given);
    }, ms, ...rest);
  };
}
