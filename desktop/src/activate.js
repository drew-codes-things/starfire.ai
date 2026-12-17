function registerDockActivate({ app, platform, getWindows }) {
  if (platform !== 'darwin') return;
  app.on('activate', () => {
    const windows = getWindows();
    if (!windows) return;
    if (!windows.focusConnect()) windows.showMain();
  });
}

module.exports = { registerDockActivate };
