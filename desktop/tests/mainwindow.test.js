const test = require('node:test');
const assert = require('node:assert/strict');
const { createWindowManager } = require('../src/windows');
const { DEFAULT_SETTINGS } = require('../src/settings');

const ADDRESS = 'https://starfire.example.com';

const LARGE_SCREEN = { x: 0, y: 0, width: 1920, height: 1040 };

function screenWith(workArea) {
  return { getCursorScreenPoint: () => ({ x: 0, y: 0 }), getDisplayNearestPoint: () => ({ workArea }) };
}

function build({ workArea = LARGE_SCREEN } = {}) {
  const windows = [];
  class FakeWindow {
    constructor(options) {
      this.options = options;
      this.reloads = 0;
      this.loads = 0;
      this.isClosed = false;
      this.pageListeners = new Map();
      this.webContents = { on: (name, handler) => this.pageListeners.set(name, handler), setWindowOpenHandler() {}, loadURL() {}, reload: () => { this.reloads += 1; }, send() {} };
      windows.push(this);
    }
    on() {}
    loadURL() { this.loads += 1; }
    loadFile() {}
    removeMenu() {}
    show() {}
    focus() {}
    hide() {}
    isMinimized() { return false; }
    isVisible() { return true; }
    isFocused() { return true; }
    close() { this.isClosed = true; }
  }
  const electron = { BrowserWindow: FakeWindow, Notification: { isSupported: () => false }, screen: screenWith(workArea), shell: {}, app: { quit() {} } };
  const controller = { get: () => ({ ...DEFAULT_SETTINGS, address: ADDRESS, closeToTray: true }) };
  const manager = createWindowManager({ electron, controller, pagesDir: '/app/pages', preloadPath: '/app/preload.js', webPreloadPath: '/app/preload-web.js', iconPath: '/app/icon.png' });
  return { manager, windows };
}

test('the starfire window gets the narrow page bridge preload and nothing weaker', () => {
  const { manager, windows } = build();
  manager.showMain();
  const preferences = windows[0].options.webPreferences;
  assert.equal(preferences.preload, '/app/preload-web.js');
  assert.equal(preferences.partition, 'persist:starfire');
  assert.equal(preferences.contextIsolation, true);
  assert.equal(preferences.sandbox, true);
  assert.equal(preferences.nodeIntegration, false);
});

test('the app\'s own pages keep their own preload and the starfire window is the only one with the page bridge', () => {
  const { manager, windows } = build();
  manager.showMain();
  manager.showSettings();
  manager.showConnect('first-run');
  const preloads = windows.map((window) => window.options.webPreferences.preload);
  assert.deepEqual(preloads, ['/app/preload-web.js', '/app/preload.js', '/app/preload.js']);
});

test('the window can say whether a sender is the starfire window, and can reload it for a changed link', () => {
  const { manager, windows } = build();
  assert.equal(manager.isMainContents(windows[0] && windows[0].webContents), false);
  manager.showMain();
  assert.equal(manager.isMainContents(windows[0].webContents), true);
  assert.equal(manager.isMainContents({}), false);
  assert.equal(manager.isMainContents(undefined), false);
  manager.reloadMain();
  assert.equal(windows[0].reloads, 1);
});

test('reloading with no starfire window open does nothing', () => {
  const { manager } = build();
  assert.doesNotThrow(() => manager.reloadMain());
});

test('a page that could not be reached is loaded again when the window is opened, and its notice goes', () => {
  const { manager, windows } = build();
  manager.showMain();
  manager.showMain();
  assert.equal(windows[0].loads, 1);
  windows[0].pageListeners.get('did-fail-load')({}, -102, 'ERR_CONNECTION_REFUSED', `${ADDRESS}/`, true);
  assert.equal(windows.length, 2);
  manager.showMain();
  assert.equal(windows[0].loads, 2);
  assert.equal(windows[1].isClosed, true);
  manager.showMain();
  assert.equal(windows[0].loads, 2);
});

test('a part of the page that fails, or a load that was replaced, does not load the page again', () => {
  const { manager, windows } = build();
  manager.showMain();
  windows[0].pageListeners.get('did-fail-load')({}, -102, 'ERR_CONNECTION_REFUSED', `${ADDRESS}/frame`, false);
  windows[0].pageListeners.get('did-fail-load')({}, -3, 'ERR_ABORTED', `${ADDRESS}/`, true);
  manager.showMain();
  assert.equal(windows[0].loads, 1);
  assert.equal(windows.length, 1);
});

test('the windows fit on a small screen with their title bar, and keep their size on a large one', () => {
  const sizesOn = (workArea) => {
    const { manager, windows } = build({ workArea });
    manager.showMain();
    manager.showSettings();
    return windows.map(({ options }) => [options.width, options.height]);
  };
  assert.deepEqual(sizesOn(LARGE_SCREEN), [[1200, 800], [520, 760]]);
  for (const workArea of [{ x: 0, y: 0, width: 1366, height: 724 }, { x: 0, y: 0, width: 1024, height: 560 }]) {
    for (const [width, height] of sizesOn(workArea)) {
      assert.ok(width <= workArea.width);
      assert.ok(height + 36 <= workArea.height);
    }
  }
});

test('focusConnect reports whether a connect window was open and focuses it', () => {
  const { manager, windows } = build();
  assert.equal(manager.focusConnect(), false);
  manager.showConnect('first-run');
  assert.equal(manager.focusConnect(), true);
  assert.equal(windows.length, 1);
});

test('leaving the starfire page is told in every way it can happen', () => {
  const listeners = new Map();
  let left = 0;
  let closesToTray = true;
  class LeavingWindow {
    constructor() {
      this.webContents = { on: (name, handler) => listeners.set(`page ${name}`, handler), setWindowOpenHandler() {} };
    }
    on(name, handler) { listeners.set(name, handler); }
    loadURL() {}
    show() {}
    focus() {}
    hide() {}
    isMinimized() { return false; }
  }
  const electron = { BrowserWindow: LeavingWindow, Notification: {}, screen: screenWith(LARGE_SCREEN), shell: {}, app: { quit() {} } };
  const controller = { get: () => ({ ...DEFAULT_SETTINGS, address: ADDRESS, closeToTray: closesToTray }) };
  createWindowManager({ electron, controller, pagesDir: '', preloadPath: '', webPreloadPath: '', iconPath: '', onMainLeft: () => { left += 1; } }).showMain();
  listeners.get('page did-start-navigation')({ isMainFrame: true, isSameDocument: true });
  listeners.get('page did-start-navigation')({ isMainFrame: false, isSameDocument: false });
  assert.equal(left, 0);
  listeners.get('page did-start-navigation')({ isMainFrame: true, isSameDocument: false });
  listeners.get('page render-process-gone')();
  listeners.get('close')({ preventDefault() {} });
  assert.equal(left, 3);
  closesToTray = false;
  listeners.get('close')({ preventDefault() {} });
  listeners.get('closed')();
  assert.equal(left, 4);
});
