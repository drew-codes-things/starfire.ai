const fs = require('node:fs');

const [logFile] = process.argv.slice(2);
const sayFile = `${logFile}.say`;
const SAY_EVERY_MS = 5;
let said = 0;

function sayWhatIsAsked() {
  if (!fs.existsSync(sayFile)) return;
  const text = fs.readFileSync(sayFile, 'utf8').slice(said);
  said += text.length;
  process.stdout.write(text);
}

setInterval(sayWhatIsAsked, SAY_EVERY_MS).unref();
process.stdin.on('data', (chunk) => fs.appendFileSync(logFile, chunk));
