const { EventEmitter } = require('node:events');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const PAGES = path.join(__dirname, '..', '..', 'pages');
const AREA = { x: 0, y: 0, width: 1400, height: 900 };

function panelRig({ area = AREA } = {}) {
  const windows = [];
  const handlers = new Map();
  class PanelWindow extends EventEmitter {
    constructor(options) {
      super();
      const { x, y, width, height } = options;
      Object.assign(this, { options, bounds: { x, y, width, height }, isUp: false, isGone: false, sent: [], stuckWhile: [] });
      this.webContents = Object.assign(new EventEmitter(), { setWindowOpenHandler: (handler) => { this.openHandler = handler; }, send: (channel) => this.sent.push(channel) });
      windows.push(this);
    }
    setAlwaysOnTop(isOnTop, level) { this.level = level; }
    setVisibleOnAllWorkspaces(isOnAll) { if (isOnAll) this.stuckWhile.push(this.isUp ? 'shown' : 'hidden'); }
    async loadFile(file) { this.file = file; }
    isVisible() { return this.isUp; }
    isDestroyed() { return this.isGone; }
    showInactive() { this.isUp = true; }
    hide() { this.isUp = false; this.emit('hide'); }
    getBounds() { return this.bounds; }
    setBounds(bounds) { this.bounds = bounds; this.emit('move'); }
    destroy() { this.isGone = true; this.isUp = false; this.emit('closed'); }
  }
  const electron = {
    BrowserWindow: PanelWindow, ipcMain: { handle: (channel, handler) => handlers.set(channel, handler) },
    screen: { getPrimaryDisplay: () => ({ workArea: area }), getAllDisplays: () => [{ bounds: area }] },
  };
  const urlOf = (page) => pathToFileURL(path.join(PAGES, page)).href;
  const call = (page, channel, value, window = windows.at(-1)) => handlers.get(channel)({ sender: window.webContents, senderFrame: { url: urlOf(page), parent: null } }, value);
  return { electron, windows, handlers, call, urlOf, pagesDir: PAGES };
}

module.exports = { panelRig };
