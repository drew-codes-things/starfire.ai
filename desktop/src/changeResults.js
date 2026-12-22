const OWN_ANSWER = /^(Edited |Created |Updated |Made \d+ edits to |(Inserted|Deleted|Replaced) cell |Error: |Not done: |The user didn't allow that|A permission rule in the settings|Plan mode is on|The plan file is kept by ArtyCode)/;
const SHORTENED_ANSWER = /^\[Hidden to save room: (?!.*A hook stopped this call)/;
const FILE_LINE = /^\d+\t/;
const AROUND_FILE_LINES = [
  /^\s*$/, /^Lines \d+-\d+ now:$/, /^\.\.\. \d+ more lines changed or around the change; read_file shows them$/, /^; nothing was changed$/,
  /^That is miss \d+ on /, /^The (whole|part) of .* as it is now \(\d+ lines( in the whole file)?\):$/,
];
const CHECK_LEFT_OUT = '(What followed was left out: ArtyCode checks a file by itself after a change, and what a check prints can hold lines of files that keep secrets. To see problems, run the check as a command.)';
const UNKNOWN_ANSWER = "ArtyCode's answer to this change is not passed on, because it can hold what a check printed. Read the file to see whether the change was made.";

function isAboutTheFile(line) {
  return FILE_LINE.test(line) || AROUND_FILE_LINES.some((pattern) => pattern.test(line));
}

function withoutCheckOutput(text) {
  const [answer, ...rest] = text.split('\n');
  if (!OWN_ANSWER.test(answer) && !SHORTENED_ANSWER.test(answer)) return UNKNOWN_ANSWER;
  const end = rest.findIndex((line) => !isAboutTheFile(line));
  return end < 0 ? text : `${[answer, ...rest.slice(0, end)].join('\n').replace(/\n+$/, '')}\n${CHECK_LEFT_OUT}`;
}

module.exports = { withoutCheckOutput };
