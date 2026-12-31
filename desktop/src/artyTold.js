const path = require('node:path');
const { bringUp, handleFromPanel, isClearOf, openPanel, placesIn } = require('./artyPanel');
const { plainText } = require('./shownText');

const TOLD_CHANNELS = { get: 'starfire-told:get', hide: 'starfire-told:hide', changed: 'starfire-told:changed' };
const TOLD_PAGE = 'arty-told.html';
const TOLD_SIZE = { width: 360, height: 220 };
const MOST_A_SECOND = 10;
const SECOND_MS = 1000;
const MOST_KEPT = 20;
const MOST_CHARS_IN_AN_ANSWER = 20000;
const PUSHED_BACK_MS = 500;

function createArtyTold({ electron, pagesDir, preloadPath, iconPath, isWanted, getTaken = () => [], now = Date.now }) {
  const { ipcMain, screen } = electron;
  let window = null;
  let isLoaded = false;
  let lines = [];
  let times = [];
  let lastNumber = 0;
  let movedAt = -Infinity;
  let isAnswering = false;

  function comesTooFast() {
    times = times.filter((time) => now() - time < SECOND_MS);
    if (times.length >= MOST_A_SECOND) return true;
    times.push(now());
    return false;
  }

  function keepClear() {
    if (!window || !isLoaded) return;
    const taken = getTaken();
    if (!isClearOf(window.getBounds(), taken)) {
      const { bottomLeft, bottomRight, topLeft } = placesIn(screen.getPrimaryDisplay().workArea, TOLD_SIZE);
      const free = [bottomLeft, bottomRight, topLeft].find((bounds) => isClearOf(bounds, taken));
      if (!free || now() - movedAt < PUSHED_BACK_MS) {
        window.hide();
        return;
      }
      movedAt = now();
      window.setBounds(free);
    }
    if (isClearOf(window.getBounds(), taken)) bringUp(window);
  }

  function close() {
    const own = window;
    window = null;
    isLoaded = false;
    lines = [];
    if (own && !own.isDestroyed()) own.destroy();
  }

  async function open() {
    const own = openPanel({ electron, iconPath, preloadPath }, placesIn(screen.getPrimaryDisplay().workArea, TOLD_SIZE).bottomLeft, { title: 'starfire: what Arty heard and said', skipTaskbar: true });
    window = own;
    const lose = () => { if (window === own) close(); };
    own.on('closed', lose);
    own.on('move', keepClear);
    own.webContents.on('render-process-gone', lose);
    try {
      await own.loadFile(path.join(pagesDir, TOLD_PAGE));
      isLoaded = window === own;
      keepClear();
    } catch (error) {
      if (window !== own) return;
      console.error(`The window with Arty's words could not be shown: ${error.message}`);
      close();
    }
  }

  function goesOn(kind, words) {
    return isAnswering && kind === 'answer' && lines.length > 0 && lines.at(-1).words.length + words.length < MOST_CHARS_IN_AN_ANSWER;
  }

  function keep(kind, words) {
    if (goesOn(kind, words)) {
      const last = lines.at(-1);
      lines = [...lines.slice(0, -1), { ...last, words: `${last.words} ${words}` }];
      return;
    }
    lastNumber += 1;
    isAnswering = kind === 'answer';
    lines = [...lines, { number: lastNumber, kind, words }].slice(-MOST_KEPT);
  }

  function answerEnded() {
    isAnswering = false;
  }

  function handleMessage({ kind, words }) {
    if (comesTooFast() || !isWanted()) return;
    keep(kind, plainText(words));
    if (!window) {
      open();
    } else if (isLoaded) {
      window.webContents.send(TOLD_CHANNELS.changed);
      keepClear();
    }
  }

  function register() {
    const panel = { ipcMain, pagesDir, page: TOLD_PAGE, getWindow: () => window };
    handleFromPanel(panel, TOLD_CHANNELS.get, () => lines);
    handleFromPanel(panel, TOLD_CHANNELS.hide, close);
  }

  return { register, handleMessage, answerEnded, keepClear, close };
}

module.exports = { createArtyTold, TOLD_CHANNELS };
