const path = require('node:path');
const { USES } = require('./artyUses');
const { bringUp, handleFromPanel, isClearOf, isInside, openPanel, placesIn } = require('./artyPanel');
const { SETTLE_MS } = require('./userGesture');

const CARD_CHANNELS = { get: 'starfire-card:get', answer: 'starfire-card:answer' };
const CARD_PAGE = 'arty-card.html';
const CARD_SIZE = { width: 460, height: 400 };
const ABOVE_FULL_SCREEN = 'screen-saver';
const LOST_EVENTS = ['closed', 'hide', 'minimize', 'unresponsive'];
const POINTER_PRESSES = new Set(['mouseDown', 'gestureTap', 'touchStart', 'pointerDown']);
const KEY_PRESSES = new Set(['rawKeyDown', 'keyDown']);
const HELD_DOWN = 'isautorepeat';

function createPressWatch({ now, settleMs }) {
  let settledFrom = Infinity;
  let keysFrom = Infinity;
  let isPressed = false;

  function seen() {
    settledFrom = now() + settleMs;
    isPressed = false;
  }

  function focused() {
    keysFrom = now() >= settledFrom ? now() + settleMs : Infinity;
  }

  function blurred() {
    keysFrom = Infinity;
    isPressed = false;
  }

  function note({ type, modifiers = [] }) {
    if (POINTER_PRESSES.has(type)) {
      isPressed = now() >= settledFrom;
      if (isPressed) keysFrom = Math.min(keysFrom, now());
    } else if (KEY_PRESSES.has(type)) {
      isPressed = now() >= settledFrom && now() >= keysFrom && !modifiers.some((modifier) => modifier.toLowerCase() === HELD_DOWN);
    }
  }

  function consume() {
    const wasPressed = isPressed;
    isPressed = false;
    return wasPressed;
  }

  return { seen, focused, blurred, note, consume };
}

function destroyWindow(window) {
  if (!window.isDestroyed()) window.destroy();
}

function createArtyCard({ electron, pagesDir, preloadPath, iconPath, getTaken = () => [], onPlaced = () => {}, now = Date.now, settleMs = SETTLE_MS }) {
  const { ipcMain, screen } = electron;
  let shown = null;

  function place() {
    const { underSign, topLeft, bottomLeft, bottomRight } = placesIn(screen.getPrimaryDisplay().workArea, CARD_SIZE);
    return [underSign, topLeft, bottomLeft, bottomRight].find((bounds) => isClearOf(bounds, getTaken())) || underSign;
  }

  function isWhollyOnScreen(window) {
    return screen.getAllDisplays().some(({ bounds }) => isInside(window.getBounds(), bounds));
  }

  function restartClock(own) {
    if (own.isRead && own.isUp) own.presses.seen();
  }

  function finish(own, isAllowed) {
    if (shown !== own) return;
    own.answer(isAllowed);
    if (shown === own) close();
  }

  function watch(own) {
    const { window, presses } = own;
    const lose = () => {
      own.isLost = true;
      finish(own, false);
    };
    LOST_EVENTS.forEach((event) => window.on(event, lose));
    window.on('move', () => { restartClock(own); onPlaced(); });
    window.on('focus', presses.focused);
    window.on('blur', presses.blurred);
    window.webContents.on('render-process-gone', lose);
    window.webContents.on('input-event', (event, input) => presses.note(input));
  }

  async function open(question, answer) {
    close();
    const window = openPanel({ electron, iconPath, preloadPath }, place(), { title: 'starfire: Arty asks' });
    const own = { window, question, answer, presses: createPressWatch({ now, settleMs }), isRead: false, isUp: false, isLost: false };
    shown = own;
    watch(own);
    window.setAlwaysOnTop(true, ABOVE_FULL_SCREEN);
    try {
      await window.loadFile(path.join(pagesDir, CARD_PAGE));
    } catch (error) {
      if (shown === own) throw error;
    }
    if (shown !== own) return;
    bringUp(window);
    own.isUp = true;
    restartClock(own);
    onPlaced();
  }

  function close() {
    const own = shown;
    shown = null;
    if (!own) return;
    if (own.isLost) setImmediate(() => destroyWindow(own.window));
    else destroyWindow(own.window);
    onPlaced();
  }

  function read() {
    if (!shown.isRead) {
      shown.isRead = true;
      restartClock(shown);
    }
    const { title, words, use, read: sources, endsAt } = shown.question;
    return { title, words, doing: USES[use], sources, msLeft: endsAt - now() };
  }

  function answerFromPage(isAllowed) {
    if (isAllowed === true && !(shown.presses.consume() && isWhollyOnScreen(shown.window))) return false;
    finish(shown, isAllowed === true);
    return true;
  }

  function register() {
    const panel = { ipcMain, pagesDir, page: CARD_PAGE, getWindow: () => shown && shown.window };
    handleFromPanel(panel, CARD_CHANNELS.get, read);
    handleFromPanel(panel, CARD_CHANNELS.answer, answerFromPage);
  }

  return { register, open, close, bounds: () => (shown && shown.isUp ? [shown.window.getBounds()] : []) };
}

module.exports = { createArtyCard, CARD_CHANNELS };
