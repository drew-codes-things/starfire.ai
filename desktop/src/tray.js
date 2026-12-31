function loadTrayImage({ nativeImage, platform, iconPath, templateIconPath }) {
  if (platform !== 'darwin') return nativeImage.createFromPath(iconPath);
  const image = nativeImage.createFromPath(templateIconPath);
  image.setTemplateImage(true);
  return image;
}

function createTray({ Tray, Menu, nativeImage, platform = process.platform, iconPath, templateIconPath, actions, shortcutLabel, artyLines = () => [], toolTip = () => 'starfire' }) {
  const tray = new Tray(loadTrayImage({ nativeImage, platform, iconPath, templateIconPath }));
  function refresh() {
    tray.setToolTip(toolTip());
    const quickLabel = shortcutLabel() ? `Quick ask (${shortcutLabel()})` : 'Quick ask';
    tray.setContextMenu(Menu.buildFromTemplate([
      { label: 'Open starfire', click: actions.open },
      { label: quickLabel, click: actions.quickAsk },
      { label: 'Settings', click: actions.settings },
      ...artyLines(),
      { type: 'separator' },
      { label: 'Quit', click: actions.quit },
    ]));
  }

  tray.on('click', actions.open);
  refresh();
  return { tray, refresh };
}

module.exports = { createTray };
