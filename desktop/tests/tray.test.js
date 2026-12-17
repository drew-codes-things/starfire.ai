const test = require('node:test');
const assert = require('node:assert/strict');
const { createTray } = require('../src/tray');

function build(platform) {
  const loaded = [];
  const templated = [];
  class FakeTray {
    constructor(image) { this.image = image; }
    setToolTip() {}
    setContextMenu() {}
    on() {}
  }
  const nativeImage = {
    createFromPath(file) {
      loaded.push(file);
      return { setTemplateImage: (value) => templated.push(value) };
    },
  };
  const Menu = { buildFromTemplate: (template) => template };
  createTray({ Tray: FakeTray, Menu, nativeImage, platform, iconPath: '/a/tray.png', templateIconPath: '/a/trayTemplate.png', shortcutLabel: () => '', actions: {} });
  return { loaded, templated };
}

test('on a Mac the tray uses the template icon and marks it as a template', () => {
  const { loaded, templated } = build('darwin');
  assert.deepEqual(loaded, ['/a/trayTemplate.png']);
  assert.deepEqual(templated, [true]);
});

test('on Linux and Windows the tray keeps the coloured icon', () => {
  for (const platform of ['linux', 'win32']) {
    const { loaded, templated } = build(platform);
    assert.deepEqual(loaded, ['/a/tray.png'], platform);
    assert.deepEqual(templated, [], platform);
  }
});
