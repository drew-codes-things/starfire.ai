const { createHash } = require('node:crypto');
const { EventEmitter } = require('node:events');
const fs = require('node:fs');
const Module = require('node:module');
const net = require('node:net');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const vm = require('node:vm');
const { SIGN_CHANNELS } = require('../../src/artySign');
const { STAND_IN, until } = require('./artyRig');

const ROOT = path.join(__dirname, '..', '..');
const ADDRESS = 'https://starfire.example.com';
const ARTY_KEY = 'sf_made-up-key-for-the-tests';
const SHA256 = 'd'.repeat(64);
const PROGRAM = `#!${process.execPath}\n${fs.readFileSync(STAND_IN, 'utf8')}`;
const settingsUrl = pathToFileURL(path.join(ROOT, 'pages', 'settings.html')).href;
const signUrl = settingsUrl.replace('settings.html', 'arty-sign.html');

const safeStorage = {
  isEncryptionAvailable: () => true, getSelectedStorageBackend: () => 'gnome_libsecret',
  encryptString: (text) => Buffer.from(Buffer.from(text).toString('hex')), decryptString: (encrypted) => Buffer.from(encrypted.toString(), 'hex').toString(),
};

function fakeElectron(userData) {
  const handlers = new Map();
  const listeners = new Map();
  const windows = [];
  const dialogs = [];
  const trays = [];
  const answers = { dialog: 1, isSessionAway: false, tellsLock: true, ozone: 'x11', timesSessionAsked: 0 };

  class FakeWindow extends EventEmitter {
    constructor(options) {
      super();
      Object.assign(this, { options, isShown: options.show !== false, isGone: false });
      this.webContents = Object.assign(new EventEmitter(), {
        setWindowOpenHandler: (handler) => { this.openHandler = handler; }, reload() {}, send: (channel) => { this.sent = channel; if (channel === SIGN_CHANNELS.ask) this.answerSign(); }, mainFrame: { url: `${ADDRESS}/`, parent: null, send() {} },
      });
      windows.push(this);
    }
    answerSign() { Promise.resolve().then(() => handlers.get(SIGN_CHANNELS.seen)({ sender: this.webContents, senderFrame: { url: signUrl, parent: null } })).catch(() => {}); }
    loadURL(url) { this.url = url; }
    async loadFile(file) { this.file = file; }
    isVisible() { return this.isShown; }
    isMinimized() { return false; }
    isFocused() { return true; }
    isDestroyed() { return this.isGone; }
    show() { this.isShown = true; this.emit('show'); }
    showInactive() { this.isShown = true; }
    hide() { this.isShown = false; this.emit('hide'); }
    focus() { this.emit('focus'); }
    removeMenu() {}
    setPosition() {}
    getBounds() { const { x = 0, y = 0, width, height } = this.options; return { x, y, width, height, ...this.bounds }; }
    setBounds(bounds) { this.bounds = bounds; }
    setAlwaysOnTop() {}
    setVisibleOnAllWorkspaces() {}
    destroy() { this.isGone = true; this.emit('closed'); }
  }
  class FakeTray {
    constructor() { trays.push(this); }
    setToolTip(text) { this.toolTip = text; }
    setContextMenu(menu) { this.menu = menu; }
    on() {}
  }
  const powerMonitor = Object.assign(new EventEmitter(), { getSystemIdleState: () => 'active' });
  const session = { setPermissionRequestHandler() {}, setPermissionCheckHandler() {}, webRequest: { onBeforeRequest() {} } };
  const app = Object.assign(new EventEmitter(), {
    setAppUserModelId() {}, getPath: () => userData, getVersion: () => '1.3.0', requestSingleInstanceLock: () => true, whenReady: async () => {},
    quit: () => app.emit('quit-asked'), exit: () => app.emit('exit-asked'), getLoginItemSettings: () => ({}), commandLine: { getSwitchValue: (name) => (name === 'ozone-platform' ? answers.ozone : '') },
  });
  return {
    handlers, listeners, windows, dialogs, trays, answers, powerMonitor,
    module: {
      powerMonitor, safeStorage,
      app, BrowserWindow: FakeWindow, Tray: FakeTray, Menu: { buildFromTemplate: (template) => template, setApplicationMenu() {} },
      Notification: Object.assign(class {}, { isSupported: () => false }), nativeImage: { createFromPath: () => ({ setTemplateImage() {} }) },
      dialog: {
        showMessageBox: async (...args) => { dialogs.push(args.at(-1)); return { response: answers.dialog }; },
        showOpenDialog: async () => ({ canceled: true, filePaths: [] }),
      },
      globalShortcut: { register: () => true, unregister() {}, unregisterAll() {}, isRegistered: () => false },
      ipcMain: { handle: (channel, handler) => handlers.set(channel, handler), on: (channel, handler) => listeners.set(channel, handler) },
      session: { fromPartition: () => session }, systemPreferences: {}, shell: { openExternal: async () => {} },
      screen: { on() {}, getAllDisplays: () => [{ bounds: { x: 0, y: 0, width: 1000, height: 800 } }], getPrimaryDisplay: () => ({ workArea: { x: 0, y: 0, width: 1000, height: 800 } }), getCursorScreenPoint: () => ({ x: 0, y: 0 }), getDisplayNearestPoint: () => ({ workArea: { x: 0, y: 0, width: 1000, height: 800 } }) },
    },
  };
}

async function freePort() {
  const server = net.createServer();
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address();
  await new Promise((resolve) => server.close(resolve));
  return port;
}

function installStandIn(userData, programEnd) {
  const program = `${PROGRAM}${programEnd}`;
  const about = { sha256: createHash('sha256').update(program).digest('hex'), size: Buffer.byteLength(program) };
  const bin = path.join(userData, 'arty-parts', 'installed', 'bin');
  fs.mkdirSync(bin, { recursive: true });
  fs.writeFileSync(path.join(bin, 'arty'), program, { mode: 0o755 });
  fs.writeFileSync(path.join(userData, 'arty-parts', 'installed.json'), JSON.stringify({ sha256: SHA256 }));
  fs.writeFileSync(path.join(userData, 'arty-parts.files.json'), JSON.stringify({ sha256: SHA256, files: { 'bin/arty': about } }));
}

async function startDesktop(t, { userData, isOn = false, hasParts = true, isInstalled = false, isSetUp = isOn, habits = [], programEnd = '', settings = {} }) {
  const logFile = path.join(userData, 'log');
  const configFile = path.join(userData, 'config.json');
  fs.writeFileSync(configFile, JSON.stringify({ address: ADDRESS, artyParts: isOn, artyPort: await freePort(), ...(isSetUp ? { artyAddress: ADDRESS } : {}), ...settings }));
  if (isSetUp) fs.writeFileSync(path.join(userData, 'arty-key'), safeStorage.encryptString(ARTY_KEY));
  if (isInstalled) installStandIn(userData, programEnd);
  const entry = { url: 'https://parts.example.com/a.tar.gz', bytes: 500e6, sha256: SHA256, unpackedBytes: 900e6, program: 'bin/arty', programSha256: createHash('sha256').update(PROGRAM).digest('hex'), args: [logFile, ...habits] };
  const list = { version: 1, systems: hasParts ? { [`${process.platform}-${process.arch}`]: entry } : {} };
  const electron = fakeElectron(userData);
  const realLoad = Module._load;
  const realInterval = global.setInterval;
  t.mock.method(Module, '_load', (request, ...rest) => {
    if (request === 'electron') return electron.module;
    if (request.endsWith('/sessionState')) return { ...realLoad(request, ...rest), createSessionCheck: () => Object.assign(async () => { electron.answers.timesSessionAsked += 1; return electron.answers.isSessionAway; }, { tellsLock: () => electron.answers.tellsLock }) };
    return request.endsWith('voiceParts.json') ? list : realLoad(request, ...rest);
  });
  t.mock.method(global, 'setInterval', (...args) => realInterval(...args).unref());
  delete require.cache[path.join(ROOT, 'main.js')];
  require(path.join(ROOT, 'main.js'));
  await until(() => electron.windows.length > 0, 'the window is there');
  const main = electron.windows[0];
  const windowAt = (page) => electron.windows.find(({ file, isGone }) => !isGone && file && file.endsWith(page));
  const click = (window) => window.webContents.emit('input-event', {}, { type: 'mouseDown' });
  const fromSettings = (channel, ...args) => electron.handlers.get(channel)({ sender: windowAt('settings.html').webContents, senderFrame: { url: settingsUrl, parent: null } }, ...args);
  const fromPanel = (page, channel, ...args) => {
    const window = windowAt(page);
    return electron.handlers.get(channel)({ sender: window.webContents, senderFrame: { url: settingsUrl.replace('settings.html', page), parent: null } }, ...args);
  };
  const quit = async () => {
    const event = { isHeld: false, preventDefault() { this.isHeld = true; } };
    const asked = new Promise((resolve) => electron.module.app.once('quit-asked', resolve));
    electron.module.app.emit('before-quit');
    electron.module.app.emit('will-quit', event);
    if (event.isHeld) await asked;
    return event.isHeld;
  };
  return { ...electron, main, windowAt, click, fromSettings, fromPanel, quit, logFile, config: () => JSON.parse(fs.readFileSync(configFile, 'utf8')) };
}

function loadPagePreload(desktop, senderFrame) {
  const exposed = {};
  const event = () => ({ sender: desktop.main.webContents, senderFrame });
  const ipcRenderer = {
    sendSync: (channel) => { const asked = event(); desktop.listeners.get(channel)(asked); return asked.returnValue; },
    invoke: (channel, ...args) => desktop.handlers.get(channel)(event(), ...args),
    send() {}, on() {},
  };
  const contextBridge = { exposeInMainWorld: (name, api) => { exposed[name] = api; } };
  vm.runInThisContext(`(function (require) { ${fs.readFileSync(path.join(ROOT, 'preload-web.js'), 'utf8')} })`)(() => ({ contextBridge, ipcRenderer }));
  return exposed;
}

module.exports = { ADDRESS, ARTY_KEY, loadPagePreload, settingsUrl, startDesktop };
