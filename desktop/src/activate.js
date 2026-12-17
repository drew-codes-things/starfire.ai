function registerDockActivate({ app, platform, getWindows }) {
  if (platform !== 'darwin') return;
  app.on('activate', () => {
    const windows = getWindows();
    if (windows) windows.showMain();
  });
}

module.exports = { registerDockActivate };
