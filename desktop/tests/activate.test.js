const test = require('node:test');
const assert = require('node:assert/strict');
const { registerDockActivate } = require('../src/activate');

function fakeApp() {
  const handlers = new Map();
  return { handlers, on: (name, handler) => handlers.set(name, handler) };
}

test('on a Mac, clicking the Dock icon shows the main window', () => {
  const app = fakeApp();
  const shown = [];
  registerDockActivate({ app, platform: 'darwin', getWindows: () => ({ focusConnect: () => false, showMain: () => shown.push('main') }) });
  app.handlers.get('activate')();
  assert.deepEqual(shown, ['main']);
});

test('on a Mac, an open connect window is focused instead of opening the main window', () => {
  const app = fakeApp();
  const shown = [];
  registerDockActivate({ app, platform: 'darwin', getWindows: () => ({ focusConnect: () => true, showMain: () => shown.push('main') }) });
  app.handlers.get('activate')();
  assert.deepEqual(shown, []);
});

test('a Dock click before the app has started does nothing', () => {
  const app = fakeApp();
  registerDockActivate({ app, platform: 'darwin', getWindows: () => null });
  assert.doesNotThrow(() => app.handlers.get('activate')());
});

test('off a Mac no activate handler is registered', () => {
  for (const platform of ['linux', 'win32']) {
    const app = fakeApp();
    registerDockActivate({ app, platform, getWindows: () => null });
    assert.equal(app.handlers.size, 0, platform);
  }
});
