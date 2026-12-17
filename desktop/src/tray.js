function loadTrayImage({ nativeImage, platform, iconPath, templateIconPath }) {
  if (platform !== 'darwin') return nativeImage.createFromPath(iconPath);
  const image = nativeImage.createFromPath(templateIconPath);
  image.setTemplateImage(true);
  return image;
}

function createTray({ Tray, Menu, nativeImage, platform = process.platform, iconPath, templateIconPath, actions, shortcutLabel }) {
  const tray = new Tray(loadTrayImage({ nativeImage, platform, iconPath, templateIconPath }));
  tray.setToolTip('starfire');

  function refresh() {
    const quickLabel = shortcutLabel() ? `Quick ask (${shortcutLabel()})` : 'Quick ask';
    tray.setContextMenu(Menu.buildFromTemplate([
      { label: 'Open starfire', click: actions.open },
      { label: quickLabel, click: actions.quickAsk },
      { label: 'Settings', click: actions.settings },
      { type: 'separator' },
      { label: 'Quit', click: actions.quit },
    ]));
  }

  tray.on('click', actions.open);
  refresh();
  return { tray, refresh };
}

module.exports = { createTray };
