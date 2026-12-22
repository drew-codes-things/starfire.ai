'use strict';

const path = require('node:path');
const electron = require('electron');

const SRC = path.join(__dirname, '..', 'desktop', 'src');
const { createWindowManager } = require(path.join(SRC, 'windows.js'));
const { isPermissionAllowed } = require(path.join(SRC, 'navigation.js'));
const { STARFIRE_PARTITION } = require(path.join(SRC, 'webPreferences.js'));

const { app, ipcMain, session } = electron;
const address = process.env.STARFIRE_TEST_ADDRESS;
const userData = process.env.STARFIRE_TEST_PROFILE;
const PAGE_QUESTIONS = ['version', 'allowed', 'unlinked', 'reply-notice'];

class UnseenWindow extends electron.BrowserWindow {
  constructor(options) {
    const { enableBlinkFeatures, ...olderPreferences } = options.webPreferences;
    const webPreferences = process.env.STARFIRE_TEST_OLDER_APP ? olderPreferences : options.webPreferences;
    super({ ...options, webPreferences, show: false, skipTaskbar: true });
  }

  show() {}

  focus() {}
}

process.on('uncaughtException', (error) => {
  process.stderr.write(`${error.stack}\n`);
  app.exit(1);
});
app.setPath('userData', userData);
for (const question of PAGE_QUESTIONS) ipcMain.on(`starfire-web:${question}`, (event) => { event.returnValue = null; });

app.whenReady().then(() => {
  const starfire = session.fromPartition(STARFIRE_PARTITION);
  starfire.setPermissionCheckHandler((contents, permission, origin, details) => isPermissionAllowed(permission, origin, address, details));
  starfire.setPermissionRequestHandler((contents, permission, callback) => callback(false));
  createWindowManager({
    electron: { ...electron, app, screen: electron.screen, shell: { openExternal() {} }, Notification: electron.Notification, BrowserWindow: UnseenWindow },
    controller: { get: () => ({ address, closeToTray: false }) },
    pagesDir: path.join(__dirname, '..', 'desktop', 'pages'),
    preloadPath: path.join(__dirname, '..', 'desktop', 'preload.js'),
    webPreloadPath: path.join(__dirname, '..', 'desktop', 'preload-web.js'),
    iconPath: path.join(__dirname, '..', 'desktop', 'assets', 'icon.png'),
  }).showMain();
});
