const path = require('node:path');
const { secureWebPreferences, LOCAL_PARTITION } = require('./webPreferences');
const { isLocalPageUrl } = require('./navigation');
const { bringUp, EDGE, isInside, putOnEveryDesktop, SIGN_SIZE } = require('./artyPanel');

const SIGN_CHANNELS = { get: 'starfire-sign:get', stop: 'starfire-sign:stop', changed: 'starfire-sign:changed', ask: 'starfire-sign:ask', seen: 'starfire-sign:seen' };
const SIGN_PAGE = 'arty-sign.html';
const BACKGROUND = '#19191c';
const BACK_WITHIN_MS = 250;
const ASK_EVERY_MS = 1000;
const UNSEEN_MS = 2000;
const FIRST_SEEN_MS = 5000;
const NOT_IN_SIGHT = 'On Wayland starfire cannot keep the sign in sight, so Arty may not listen, look or press there.';
const ASKED_FOR_WAYLAND = `${NOT_IN_SIGHT} Start starfire without STARFIRE_WAYLAND=1 to use Arty.`;
const ANOTHER_DISPLAY = `${NOT_IN_SIGHT} Start starfire without --ozone-platform to use Arty.`;
const NO_LAUNCHER = `starfire was started without its launcher, so it may run on Wayland. ${NOT_IN_SIGHT} Quit starfire and start it from the app menu to use Arty.`;
const DISPLAY_ARGUMENT = '--ozone-platform=';
const LOST_EVENTS = ['closed', 'hide', 'minimize', 'unresponsive'];
const SCREEN_EVENTS = ['display-removed', 'display-metrics-changed'];
const ABOVE_FULL_SCREEN = 'screen-saver';

function createArtySign({
  electron, pagesDir, preloadPath, iconPath, onStop, onPlaced = () => {}, platform = process.platform, askEveryMs = ASK_EVERY_MS, unseenMs = UNSEEN_MS, firstSeenMs = FIRST_SEEN_MS,
}) {
  const { app, BrowserWindow, ipcMain, screen } = electron;
  let window = null;
  let loaded = null;
  let shownUses = [];
  let keepOnScreen = () => {};
  let loseSign = () => {};
  let watching = null;

  function isFromSign(event) {
    return Boolean(window) && event.sender === window.webContents && Boolean(event.senderFrame) && !event.senderFrame.parent
      && isLocalPageUrl(event.senderFrame.url, pagesDir);
  }

  function handle(channel, handler) {
    ipcMain.handle(channel, (event) => {
      if (!isFromSign(event)) throw new Error(`Refused ${channel}: it did not come from its own window.`);
      return handler();
    });
  }

  function place() {
    const { x, y, width } = screen.getPrimaryDisplay().workArea;
    return { x: x + width - SIGN_SIZE.width - EDGE, y: y + EDGE };
  }

  function isOnScreen(own) {
    return screen.getAllDisplays().some(({ bounds }) => isInside(own.getBounds(), bounds));
  }

  function bringBack(own, lose) {
    if (window !== own || isOnScreen(own)) return;
    own.setBounds({ ...SIGN_SIZE, ...place() });
    setTimeout(() => { if (window === own && !isOnScreen(own)) lose(); }, BACK_WITHIN_MS);
  }

  function stopWatching() {
    if (!watching) return;
    clearInterval(watching.asking);
    clearTimeout(watching.deadline);
    watching.settle();
    watching = null;
  }

  function startWatching(own) {
    const ask = () => own.webContents.send(SIGN_CHANNELS.ask);
    watching = { asking: setInterval(ask, askEveryMs), deadline: setTimeout(() => loseSign(), firstSeenMs) };
    watching.firstSeen = new Promise((resolve) => { watching.settle = resolve; });
    ask();
  }

  function noteSeen() {
    if (!watching) return;
    clearTimeout(watching.deadline);
    watching.deadline = setTimeout(() => loseSign(), unseenMs);
    watching.settle();
  }

  function open() {
    const own = new BrowserWindow({
      ...SIGN_SIZE, ...place(), show: false, frame: false, resizable: false, minimizable: false, maximizable: false, alwaysOnTop: true, skipTaskbar: true,
      title: 'starfire: Arty is in use', icon: iconPath, backgroundColor: BACKGROUND,
      webPreferences: secureWebPreferences({ partition: LOCAL_PARTITION, preload: preloadPath }),
    });
    window = own;
    const lose = () => {
      if (window !== own) return;
      window = null;
      stopWatching();
      onStop();
      setImmediate(() => { if (!own.isDestroyed()) own.destroy(); });
    };
    LOST_EVENTS.forEach((event) => own.on(event, lose));
    keepOnScreen = () => bringBack(own, lose);
    loseSign = lose;
    own.on('move', () => { keepOnScreen(); onPlaced(); });
    own.webContents.on('render-process-gone', lose);
    own.webContents.on('will-navigate', (event) => event.preventDefault());
    own.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
    own.setAlwaysOnTop(true, ABOVE_FULL_SCREEN);
    putOnEveryDesktop(own);
    return own.loadFile(path.join(pagesDir, SIGN_PAGE));
  }

  async function show(uses) {
    shownUses = uses;
    if (!window) loaded = open();
    const own = window;
    await loaded;
    if (!own || window !== own) throw new Error('The sign was closed.');
    own.webContents.send(SIGN_CHANNELS.changed);
    bringUp(own, platform);
    onPlaced();
    if (!watching) startWatching(own);
    await watching.firstSeen;
    if (window !== own) throw new Error('The sign was closed.');
  }

  function whyNot() {
    if (platform !== 'linux' || app.commandLine.getSwitchValue('ozone-platform') === 'x11') return '';
    if (process.env.STARFIRE_WAYLAND) return ASKED_FOR_WAYLAND;
    return process.argv.some((argument) => argument.startsWith(DISPLAY_ARGUMENT)) ? ANOTHER_DISPLAY : NO_LAUNCHER;
  }

  function hide() {
    const own = window;
    window = null;
    stopWatching();
    if (own && !own.isDestroyed()) own.destroy();
    onPlaced();
  }

  function register() {
    SCREEN_EVENTS.forEach((event) => screen.on(event, () => keepOnScreen()));
    handle(SIGN_CHANNELS.get, () => shownUses);
    handle(SIGN_CHANNELS.stop, () => onStop());
    handle(SIGN_CHANNELS.seen, noteSeen);
  }

  return { register, show, hide, whyNot, bounds: () => (window && window.isVisible() ? [window.getBounds()] : []) };
}

module.exports = { createArtySign, SIGN_CHANNELS };
