(function () {
  const bridge = window.starfireCard;
  const byId = (id) => document.getElementById(id);
  const words = byId('words');
  const allow = byId('allow');
  const status = byId('status');
  const READ_FIRST_MS = 900;
  const END_SLACK_PIXELS = 4;
  const OVERLAP_PIXELS = 24;
  const MOST_EMPTY_LINES = 3;
  const MOST_BLANKS_AS_CODES = 3;
  const BLANK_CODE = '\\u0020';
  const NEWLINE_CODE = '\\n';
  const ENDS_WITH_ENTER = 'This step ends with Enter: this runs at once.';
  const TICK_MS = 1000;
  const LAST_CALL_SECONDS = 10;
  const SOURCE_WORDS = { page: 'a web page', picture: 'a picture', screen: 'your screen' };
  let hasWaited = false;
  let hasSeenEnd = false;
  let seenTo = 0;

  function noteWhatIsSeen() {
    if (words.scrollTop > seenTo + END_SLACK_PIXELS) words.scrollTop = Math.max(0, seenTo - OVERLAP_PIXELS);
    else seenTo = Math.max(seenTo, words.scrollTop + words.clientHeight);
    hasSeenEnd = hasSeenEnd || seenTo >= words.scrollHeight - END_SLACK_PIXELS;
  }

  function startOver() {
    seenTo = 0;
    refresh();
  }

  function refresh() {
    noteWhatIsSeen();
    allow.disabled = !(hasWaited && hasSeenEnd);
    if (!hasSeenEnd) status.textContent = 'Scroll through all the words to allow this.';
    else if (status.textContent.startsWith('Scroll')) status.textContent = '';
  }

  function node(text, className) {
    const span = document.createElement('span');
    span.className = className;
    span.textContent = text;
    return span;
  }

  function lineNode(line, isEnter, lineEnd) {
    const shown = line.trimEnd();
    const blanks = line.length - shown.length;
    const whole = node('', 'card-line');
    whole.append(node(shown, ''));
    if (blanks > 0) whole.append(node(blanks > MOST_BLANKS_AS_CODES ? `${blanks} blanks` : BLANK_CODE.repeat(blanks), 'card-mark'));
    if (isEnter) whole.append(node(NEWLINE_CODE, 'card-mark'));
    whole.append(node(lineEnd, ''));
    return whole;
  }

  function lineNodes(text) {
    const lines = text.split('\n');
    const endsInNewline = lines.at(-1) === '';
    if (endsInNewline) lines.pop();
    const lastShown = lines.findLastIndex((line) => line.trim() !== '');
    const nodes = [];
    for (let at = 0; at < lines.length; at += 1) {
      const next = lines.findIndex((line, index) => index >= at && line.trim() !== '');
      const empty = (next === -1 ? lines.length : next) - at;
      if (empty > MOST_EMPTY_LINES) {
        nodes.push(node(`${empty} empty lines`, 'card-line card-mark'));
        at += empty - 1;
      } else {
        const hasNewline = at < lines.length - 1 || endsInNewline;
        nodes.push(lineNode(lines[at], hasNewline && at >= lastShown, hasNewline ? '\n' : ''));
      }
    }
    return nodes;
  }

  function sourcesText(sources) {
    if (!sources) return 'Arty did not say whether it read a web page, a picture or a screen before it asked.';
    return `Arty read ${sources.map((source) => SOURCE_WORDS[source]).join(' and ')} before it asked. What was written there may be the reason for this step.`;
  }

  function startCountdown(msLeft) {
    const endsAt = Date.now() + msLeft;
    const tick = () => {
      const seconds = Math.max(0, Math.ceil((endsAt - Date.now()) / TICK_MS));
      byId('countdown').textContent = `Without an answer it is a no in ${seconds} s.`;
      if (seconds === LAST_CALL_SECONDS) status.textContent = `${LAST_CALL_SECONDS} seconds left to answer.`;
    };
    tick();
    setInterval(tick, TICK_MS);
  }

  async function answer(isAllowed) {
    const isTaken = await bridge.answer(isAllowed);
    if (!isTaken) status.textContent = 'That did not count. Read it, then click Allow.';
  }

  function show({ title, words: text, doing, sources, msLeft }) {
    byId('doing').textContent = `Arty is ${doing} and asks:`;
    byId('title').textContent = title;
    words.append(...lineNodes(text));
    byId('ends').hidden = !/\n *$/.test(text);
    byId('ends').textContent = byId('ends').hidden ? '' : ENDS_WITH_ENTER;
    byId('sources').hidden = Array.isArray(sources) && sources.length === 0;
    byId('sources').textContent = byId('sources').hidden ? '' : sourcesText(sources);
    startCountdown(msLeft);
    words.addEventListener('scroll', refresh);
    window.addEventListener('resize', startOver);
    refresh();
    setTimeout(() => {
      hasWaited = true;
      refresh();
    }, READ_FIRST_MS);
  }

  byId('deny').addEventListener('click', () => answer(false));
  allow.addEventListener('click', () => answer(true));
  window.addEventListener('keydown', (event) => { if (event.key === 'Escape') answer(false); });
  window.addEventListener('focus', () => { if (document.activeElement === document.body) words.focus(); });
  bridge.get().then(show).catch(() => answer(false));
})();
