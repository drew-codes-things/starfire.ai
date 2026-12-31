const path = require('node:path');
const { secureWebPreferences, LOCAL_PARTITION } = require('./webPreferences');
const { isLocalPageUrl } = require('./navigation');

const SIGN_SIZE = { width: 380, height: 190 };
const EDGE = 16;
const BACKGROUND = '#19191c';

function isInside(inner, outer) {
  return inner.x >= outer.x && inner.y >= outer.y && inner.x + inner.width <= outer.x + outer.width && inner.y + inner.height <= outer.y + outer.height;
}

function overlaps(one, other) {
  return one.x < other.x + other.width && other.x < one.x + one.width && one.y < other.y + other.height && other.y < one.y + one.height;
}

function isClearOf(bounds, taken) {
  return !taken.some((other) => overlaps(bounds, other));
}

function placesIn({ x, y, width, height }, size) {
  const [left, right] = [x + EDGE, x + width - size.width - EDGE];
  const [top, bottom] = [y + EDGE, y + height - size.height - EDGE];
  const underSign = top + SIGN_SIZE.height + EDGE;
  return { underSign: { ...size, x: right, y: underSign }, topLeft: { ...size, x: left, y: top }, bottomLeft: { ...size, x: left, y: bottom }, bottomRight: { ...size, x: right, y: bottom } };
}

function putOnEveryDesktop(window) {
  window.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
}

function bringUp(window, platform = process.platform) {
  if (window.isVisible()) return;
  window.showInactive();
  if (platform === 'linux') putOnEveryDesktop(window);
}

function openPanel({ electron, iconPath, preloadPath }, bounds, options) {
  const window = new electron.BrowserWindow({
    ...bounds, show: false, frame: false, resizable: false, minimizable: false, maximizable: false, alwaysOnTop: true, icon: iconPath, backgroundColor: BACKGROUND, ...options,
    webPreferences: secureWebPreferences({ partition: LOCAL_PARTITION, preload: preloadPath }),
  });
  window.webContents.on('will-navigate', (event) => event.preventDefault());
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  putOnEveryDesktop(window);
  return window;
}

function handleFromPanel({ ipcMain, pagesDir, page, getWindow }, channel, handler) {
  ipcMain.handle(channel, (event, value) => {
    const window = getWindow();
    const isOwn = Boolean(window) && event.sender === window.webContents && Boolean(event.senderFrame) && !event.senderFrame.parent
      && isLocalPageUrl(event.senderFrame.url, pagesDir) && path.posix.basename(new URL(event.senderFrame.url).pathname) === page;
    if (!isOwn) throw new Error(`Refused ${channel}: it did not come from its own window.`);
    return handler(value);
  });
}

module.exports = { bringUp, handleFromPanel, isClearOf, isInside, openPanel, placesIn, putOnEveryDesktop, EDGE, SIGN_SIZE };
