const path = require('node:path');
const { secureWebPreferences, LOCAL_PARTITION } = require('./webPreferences');
const { isLocalPageUrl } = require('./navigation');
const { createFolderViewer } = require('./folderViewer');

const ALLOW_CHANNELS = { get: 'starfire-allow:get', answer: 'starfire-allow:answer' };
const VIEWER_CHANNELS = { about: 'starfire-viewer:about', list: 'starfire-viewer:list', read: 'starfire-viewer:read' };
const ALLOW_PAGE = 'allow.html';
const VIEWER_PAGE = 'viewer.html';
const ALLOW_SIZE = { width: 820, height: 640, minWidth: 480, minHeight: 360 };
const VIEWER_SIZE = { width: 960, height: 700, minWidth: 480, minHeight: 360 };
const BACKGROUND = '#19191c';
const READ_BEFORE_ALLOW_MS = 800;
const INSTALL_PAGE = 'https://github.com/drew-codes-things/ArtyCode#install';
const INSTALL_COMMANDS = {
  linux: 'curl -fsSL https://raw.githubusercontent.com/drew-codes-things/ArtyCode/main/install.sh | bash',
  darwin: 'curl -fsSL https://raw.githubusercontent.com/drew-codes-things/ArtyCode/main/install.sh | bash',
  win32: 'powershell -ExecutionPolicy Bypass -File .\\install.ps1',
};
const MISSING_CHOICES = ['Open the install page', 'Show the command', 'Only look at files', 'Cancel'];
const [OPEN_PAGE, SHOW_COMMAND, LOOK, CANCEL] = MISSING_CHOICES.keys();

function createFolderWindows({ electron, pagesDir, allowPreloadPath, viewerPreloadPath, iconPath, getParent, platform = process.platform, now = Date.now }) {
  const { BrowserWindow, dialog, ipcMain, shell } = electron;
  const queue = [];
  let shown = null;
  let viewer = null;

  function isFromPage(event, window, page) {
    return Boolean(window) && event.sender === window.webContents && Boolean(event.senderFrame) && !event.senderFrame.parent
      && isLocalPageUrl(event.senderFrame.url, pagesDir) && new URL(event.senderFrame.url).pathname.endsWith(`/${page}`);
  }

  function localWindow(size, title, preload, page) {
    const parent = getParent();
    const window = new BrowserWindow({
      ...size, ...(parent ? { parent } : {}), title, icon: iconPath, backgroundColor: BACKGROUND, autoHideMenuBar: true, minimizable: false,
      webPreferences: secureWebPreferences({ partition: LOCAL_PARTITION, preload }),
    });
    window.webContents.on('will-navigate', (event) => event.preventDefault());
    window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
    window.removeMenu();
    window.loadFile(path.join(pagesDir, page));
    return window;
  }

  function showNext() {
    if (shown || queue.length === 0) return;
    const { request, resolve } = queue.shift();
    const window = localWindow(ALLOW_SIZE, 'starfire: allow this?', allowPreloadPath, ALLOW_PAGE);
    const own = { window, request, resolve, readAt: 0, isAllowed: false };
    shown = own;
    window.on('closed', () => {
      shown = null;
      own.resolve(own.isAllowed);
      showNext();
    });
  }

  function ask(request) {
    return new Promise((resolve) => {
      queue.push({ request, resolve });
      showNext();
    });
  }

  function closeAll() {
    queue.splice(0).forEach(({ resolve }) => resolve(false));
    if (shown) shown.window.destroy();
  }

  function answer(isAllowed) {
    if (isAllowed === true && (shown.readAt === 0 || now() - shown.readAt < READ_BEFORE_ALLOW_MS)) return false;
    shown.isAllowed = isAllowed === true;
    shown.window.destroy();
    return true;
  }

  function handle(channel, getWindow, page, handler) {
    ipcMain.handle(channel, (event, value) => {
      if (!isFromPage(event, getWindow(), page)) throw new Error(`Refused ${channel}: it did not come from its own window.`);
      return handler(value);
    });
  }

  function register() {
    const allowWindow = () => shown && shown.window;
    const viewerWindow = () => viewer && viewer.window;
    handle(ALLOW_CHANNELS.get, allowWindow, ALLOW_PAGE, () => {
      shown.readAt = shown.readAt || now();
      return shown.request;
    });
    handle(ALLOW_CHANNELS.answer, allowWindow, ALLOW_PAGE, answer);
    handle(VIEWER_CHANNELS.about, viewerWindow, VIEWER_PAGE, () => ({ name: viewer.files.name }));
    handle(VIEWER_CHANNELS.list, viewerWindow, VIEWER_PAGE, (place) => viewer.files.list(place));
    handle(VIEWER_CHANNELS.read, viewerWindow, VIEWER_PAGE, (place) => viewer.files.read(place));
  }

  function closeViewer() {
    if (viewer) viewer.window.destroy();
  }

  function openViewer(folder) {
    closeViewer();
    const files = createFolderViewer(folder);
    const window = localWindow(VIEWER_SIZE, `starfire: ${files.name} (look only)`, viewerPreloadPath, VIEWER_PAGE);
    const own = { window, files };
    viewer = own;
    window.on('closed', () => { if (viewer === own) viewer = null; });
  }

  function messageBox(options) {
    const parent = getParent();
    return parent ? dialog.showMessageBox(parent, options) : dialog.showMessageBox(options);
  }

  async function pickFolder() {
    const options = { title: 'Pick the folder to work on', buttonLabel: 'Work on this folder', properties: ['openDirectory'] };
    const parent = getParent();
    const picked = await (parent ? dialog.showOpenDialog(parent, options) : dialog.showOpenDialog(options));
    return picked.canceled || picked.filePaths.length !== 1 ? '' : picked.filePaths[0];
  }

  async function confirmOnline({ folder, model, connection }) {
    const { response } = await messageBox({
      type: 'warning', title: 'This model is online', buttons: ['Send file contents to it', 'Cancel'], defaultId: 1, cancelId: 1, noLink: true,
      message: 'The model you picked is not on your own server.',
      detail: `Everything it reads in ${folder} is sent over the internet to ${model}${connection ? ` (${connection})` : ''}: file contents, file names and what commands print. Files that keep secrets, such as .env, are left out by their name, but a secret inside another file is not noticed.\n\nPick a local model instead if the folder must stay at home.`,
    });
    return response === 0;
  }

  async function confirmFolder({ folder, notes }) {
    const { response } = await messageBox({
      type: 'warning', title: 'Before you open this folder', buttons: ['Open the folder', 'Cancel'], defaultId: 1, cancelId: 1, noLink: true,
      message: `Work on ${folder}?`, detail: notes.join('\n\n'),
    });
    return response === 0;
  }

  async function offerWithoutHelper(folder) {
    const { response } = await messageBox({
      type: 'info', title: 'ArtyCode is needed', buttons: MISSING_CHOICES, defaultId: OPEN_PAGE, cancelId: CANCEL, noLink: true,
      message: 'Working on a folder needs ArtyCode on this computer.',
      detail: 'starfire Desktop does not download or install it for you. Install it yourself, then open the folder again. Until then you can look at the files, without changes and without the chat.',
    });
    if (response === OPEN_PAGE) await shell.openExternal(INSTALL_PAGE);
    if (response === SHOW_COMMAND) {
      await messageBox({
        type: 'info', title: 'Install ArtyCode', buttons: ['Close'], message: 'Run this in a terminal yourself:',
        detail: `${INSTALL_COMMANDS[platform] || INSTALL_COMMANDS.linux}${platform === 'win32' ? '\n\nRun it inside a downloaded copy of ArtyCode.' : ''}\n\nThe steps are explained at ${INSTALL_PAGE}`,
      });
    }
    if (response !== LOOK) return false;
    openViewer(folder);
    return true;
  }

  function reportCrash({ reason, detail, note }) {
    messageBox({ type: 'error', title: 'The folder was closed', buttons: ['Close'], message: `${reason}${note}`, detail: detail ? `The last thing ArtyCode printed:\n${detail}` : '' })
      .catch((error) => console.error(`The crash of ArtyCode could not be shown: ${error.message}`));
  }

  return { register, prompts: { ask, closeAll }, dialogs: { pickFolder, confirmOnline, confirmFolder, offerWithoutHelper, reportCrash }, closeViewer };
}

module.exports = { createFolderWindows, ALLOW_CHANNELS, VIEWER_CHANNELS, READ_BEFORE_ALLOW_MS };
