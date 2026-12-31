const electron = require('electron');
const path = require('node:path');
const { createSettingsController } = require('./src/controller');
const { createArtyLink } = require('./src/artyLink');
const { offerFile, readOffer } = require('./src/linkOffer');
const { loadSettings } = require('./src/settings');
const { applyAutostart, programPath } = require('./src/autostart');
const { acceleratorFromKeyEvent } = require('./src/shortcut');
const { registerIpc } = require('./src/ipc');
const { isPageBridgeChanged, registerWebBridge, registerVersionAnswer, registerReplyNotice, registerFilesBridge, registerArtyBridge, sendFilesEvent } = require('./src/webBridge');
const { isLocalPageUrl, isPermissionAllowed } = require('./src/navigation');
const { shouldNotify, replyNotification } = require('./src/notify');
const { parseLaunchArgs, isHiddenLaunch } = require('./src/launch');
const { createWindowManager } = require('./src/windows');
const { createFolderWindows } = require('./src/folderWindows');
const { createFolderSession } = require('./src/folderSession');
const { createStarfireModels } = require('./src/starfireModels');
const { createTray } = require('./src/tray');
const voicePartsList = require('./src/voiceParts.json');
const { createVoiceParts, partsFor } = require('./src/voiceParts');
const { createArtyProgram } = require('./src/artyProgram');
const { createOldArtyCheck } = require('./src/oldArty');
const { createArtyUses } = require('./src/artyUses');
const { createArtySign } = require('./src/artySign');
const { createArtyAsks } = require('./src/artyAsks');
const { createArtyCard } = require('./src/artyCard');
const { createArtyTold } = require('./src/artyTold');
const { createArtyKey } = require('./src/artyKey');
const { createArtyData } = require('./src/artyData');
const { createArtySetup } = require('./src/artySetup');
const { createAwayWatch } = require('./src/awayWatch');
const { createSessionCheck, NOT_TOLD } = require('./src/sessionState');
const { createArtyParts } = require('./src/artyParts');
const { artyLines, artyToolTip } = require('./src/artyTray');
const { registerDockActivate } = require('./src/activate');
const { resolvePermission } = require('./src/microphone');
const { STARFIRE_PARTITION, LOCAL_PARTITION } = require('./src/webPreferences');

const { app, dialog, Menu, Notification, Tray, nativeImage, globalShortcut, ipcMain, session, systemPreferences } = electron;

const APP_ID = 'app.starfire.desktop';
const PAGES_DIR = path.join(__dirname, 'pages');
const PRELOAD_PATH = path.join(__dirname, 'preload.js');
const WEB_PRELOAD_PATH = path.join(__dirname, 'preload-web.js');
const ALLOW_PRELOAD_PATH = path.join(__dirname, 'preload-allow.js');
const VIEWER_PRELOAD_PATH = path.join(__dirname, 'preload-viewer.js');
const SIGN_PRELOAD_PATH = path.join(__dirname, 'preload-sign.js');
const CARD_PRELOAD_PATH = path.join(__dirname, 'preload-card.js');
const TOLD_PRELOAD_PATH = path.join(__dirname, 'preload-told.js');
const ICON_PATH = path.join(__dirname, 'assets', 'icon.png');
const TRAY_ICON_PATH = path.join(__dirname, 'assets', 'tray.png');
const TRAY_TEMPLATE_ICON_PATH = path.join(__dirname, 'assets', 'trayTemplate.png');
const CONNECTED_PAUSE_MS = 700;
const SETTINGS_PAGE = 'settings.html';
const TRY_NEEDS_A_CLICK = { ok: false, error: 'Click Try it in this window to try the link.' };
const AUTO_LINK_EVERY_MS = 30000;
const ARTY_PARTS_FOLDER = 'arty-parts';
const ARTY_DATA_FOLDER = 'arty-data';
const ARTY_KEY_FILE = 'arty-key';
const ARTY_NEEDS_A_CLICK = { ok: false, error: 'Click again in this window.' };

let windows = null;
let controller = null;
let trayHandle = null;
let artyLink = null;
let folderSession = null;
let artyParts = null;
let artyTold = null;
let hasStoppedWork = false;

function setAutostart(enabled) {
  applyAutostart({ enabled, platform: process.platform, execPath: programPath(), app });
}

function installStarfireSession() {
  const starfire = session.fromPartition(STARFIRE_PARTITION);
  starfire.setPermissionRequestHandler((contents, permission, callback, details) => {
    const allowed = isPermissionAllowed(permission, details.requestingUrl, controller.get().address, details);
    resolvePermission({ allowed, permission, platform: process.platform, systemPreferences }).then(callback, () => callback(false));
  });
  starfire.setPermissionCheckHandler((contents, permission, requestingOrigin, details) => (
    isPermissionAllowed(permission, requestingOrigin, controller.get().address, details)
  ));
}

function showReplyNotice() {
  const settings = controller.get();
  const visible = windows.isMainVisible();
  if (!shouldNotify({ enabled: settings.notifications, windowVisible: visible, windowFocused: windows.mainIsFocused() })) return;
  if (!Notification.isSupported()) return;
  const notification = new Notification(replyNotification());
  notification.on('click', () => windows.showMain());
  notification.show();
}

function installLocalSession() {
  const local = session.fromPartition(LOCAL_PARTITION);
  local.setPermissionRequestHandler((contents, permission, callback) => callback(false));
  local.setPermissionCheckHandler(() => false);
  local.webRequest.onBeforeRequest({ urls: ['http://*/*', 'https://*/*', 'ws://*/*', 'wss://*/*'] }, (details, callback) => callback({ cancel: true }));
}

function isLocalSender(event) {
  return Boolean(event.senderFrame) && !windows.isMainContents(event.sender) && isLocalPageUrl(event.senderFrame.url, PAGES_DIR);
}

function isSettingsSender(event) {
  return isLocalSender(event) && !event.senderFrame.parent && windows.isSettingsContents(event.sender) && new URL(event.senderFrame.url).pathname.endsWith(`/${SETTINGS_PAGE}`);
}

function buildMenu() {
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    {
      label: 'starfire',
      submenu: [
        { label: 'Quick ask', click: () => windows.showQuickAsk() },
        { label: 'Settings', click: () => windows.showSettings() },
        { type: 'separator' },
        { label: 'Quit', click: () => app.quit() },
      ],
    },
    { role: 'editMenu' },
    { role: 'viewMenu' },
  ]));
}

function createFolderWork() {
  const folderWindows = createFolderWindows({
    electron, pagesDir: PAGES_DIR, allowPreloadPath: ALLOW_PRELOAD_PATH, viewerPreloadPath: VIEWER_PRELOAD_PATH, iconPath: ICON_PATH,
    getParent: () => windows.mainWindow(),
  });
  folderWindows.register();
  const starfire = createStarfireModels({
    session: session.fromPartition(STARFIRE_PARTITION),
    getAddress: () => controller.get().address,
  });
  return createFolderSession({
    starfire, dialogs: folderWindows.dialogs, prompts: folderWindows.prompts, home: app.getPath('home'), privateFolders: [app.getPath('userData')],
    emit: (value) => sendFilesEvent({ window: windows.mainWindow(), address: controller.get().address, value }),
  });
}

function closeFolder() {
  if (folderSession) folderSession.close().catch((error) => console.error(`The folder could not be closed cleanly: ${error.message}`));
}

function stopWorkBeforeQuitting(event) {
  if (hasStoppedWork) return;
  const closing = [];
  if (folderSession && folderSession.isOpen()) closing.push(folderSession);
  if (artyParts && artyParts.isBusy()) closing.push(artyParts);
  if (closing.length === 0) return;
  event.preventDefault();
  hasStoppedWork = true;
  Promise.allSettled(closing.map((work) => work.close())).then(() => app.quit());
}

async function confirmVoiceParts({ download, unpacked, folder, host }) {
  const { response } = await dialog.showMessageBox({
    type: 'question', title: 'Fetch the voice parts?', buttons: ['Download', 'Cancel'], defaultId: 1, cancelId: 1, noLink: true,
    message: `Arty needs its voice parts: a download of ${download}.`,
    detail: `They come from ${host} and take ${unpacked} in this folder:\n${folder}\n\nRemove in the settings deletes that folder again.`,
  });
  return response === 0;
}

async function confirmDataRemoval() {
  const { response } = await dialog.showMessageBox({
    type: 'question', title: "Delete Arty's data too?", buttons: ['Delete it too', 'Keep it'], defaultId: 1, cancelId: 1, noLink: true,
    message: "The voice parts are removed. Delete Arty's data too?",
    detail: `That is its history, its wake words, its settings and the saved key, in this folder:\n${app.getPath('userData')}\n\nThis cannot be undone.`,
  });
  return response === 0;
}

function artyChoice() {
  const { address, artyAddress, artyVoice, artyTold: showsTold } = controller.get();
  return { address: artyAddress, voice: artyVoice, showsTold, suggestedAddress: address };
}

function createArtyWork() {
  const parts = partsFor(voicePartsList, `${process.platform}-${process.arch}`);
  const folder = path.join(app.getPath('userData'), ARTY_PARTS_FOLDER);
  const files = createVoiceParts({ folder, parts });
  const data = createArtyData({ folder: path.join(app.getPath('userData'), ARTY_DATA_FOLDER) });
  const key = createArtyKey({ file: path.join(app.getPath('userData'), ARTY_KEY_FILE), safeStorage: electron.safeStorage });
  const refreshTray = () => trayHandle && trayHandle.refresh();
  const getOldArtyPort = () => controller.get().artyPort;
  const panel = { electron, pagesDir: PAGES_DIR, iconPath: ICON_PATH, onPlaced: () => artyTold.keepClear() };
  const sign = createArtySign({ ...panel, preloadPath: SIGN_PRELOAD_PATH, onStop: () => uses.stopAll() });
  const card = createArtyCard({ ...panel, preloadPath: CARD_PRELOAD_PATH, getTaken: sign.bounds });
  artyTold = createArtyTold({ ...panel, preloadPath: TOLD_PRELOAD_PATH, isWanted: () => controller.get().artyTold, getTaken: () => [...sign.bounds(), ...card.bounds()] });
  const program = createArtyProgram({
    getCommand: files.checkedCommand,
    isOldArtyRunning: createOldArtyCheck({ getPort: getOldArtyPort }),
    getOldArtyPort,
    onState: refreshTray,
    onMessage: (message) => receivers.get(message.type)?.handleMessage(message),
    onReady: () => setup.programReady(),
    onGone: () => [asks, uses, setup].forEach((part) => part.programGone()),
  });
  const uses = createArtyUses({
    send: program.send, sign, endProgram: program.endAtOnce, whyNot: sign.whyNot, onChange: () => { refreshTray(); awayWatch.refresh(); }, onEnd: (use) => {
      asks.useEnded(use);
      if (!uses.list().some((left) => left.use === 'listen')) artyTold.answerEnded();
    },
  });
  const asks = createArtyAsks({ send: program.send, card, uses, refuseProgram: program.refuse });
  const setup = createArtySetup({ getChoice: artyChoice, saveChoice: controller.setArtyChoice, key, data, send: program.send, endProgram: program.endSlowSetup, onChange: refreshTray });
  const receivers = new Map([['set', setup], ['unset', setup], ['used', uses], ['stopped', uses], ['ask', asks], ['withdraw', asks], ['told', artyTold]]);
  const isSessionAway = createSessionCheck();
  const awayWatch = createAwayWatch({
    powerMonitor: electron.powerMonitor, isInUse: () => uses.list().length > 0, stopUses: uses.stopAll, endProgram: program.endAtOnce, isSessionAway,
  });
  awayWatch.register();
  [sign, card, artyTold].forEach((window) => window.register());
  return createArtyParts({
    parts, files, folder, program, uses, setup, data, isSwitchedOn: () => controller.get().artyParts, saveSwitch: controller.setArtyParts,
    confirmDownload: confirmVoiceParts, confirmDataRemoval, onChange: refreshTray, onBegin: isSessionAway, onHalt: artyTold.close,
    getNotes: () => [sign.whyNot(), isSessionAway.tellsLock() ? '' : NOT_TOLD].filter(Boolean),
  });
}

function afterArtyClick(sender, work) {
  return windows.consumeSettledGesture(sender) ? work() : ARTY_NEEDS_A_CLICK;
}

function showArtyTold(isShown) {
  if (!isShown) artyTold.close();
  return controller.setArtyTold(isShown);
}

function handleLaunch(argv) {
  const launch = parseLaunchArgs(argv);
  if (launch.quickAsk) {
    windows.showQuickAsk();
    return;
  }
  windows.showMain();
}

function tryLinkingByItself() {
  artyLink.linkByItself().then((result) => {
    if (!result.ok && !result.skipped) console.error(`Could not link to Arty Desktop by itself: ${result.error}`);
  }).catch((error) => console.error(`Linking to Arty Desktop by itself failed: ${error.message}`));
}

function turnedOnLinkingByItself(current, previous) {
  return (current.artyLink && !previous.artyLink) || (current.artyAutoLink && !previous.artyAutoLink) || (!current.artyLinkTurnedOff && previous.artyLinkTurnedOff);
}

function startApp() {
  app.setAppUserModelId(APP_ID);
  const settingsFile = path.join(app.getPath('userData'), 'config.json');
  const loaded = loadSettings(settingsFile);
  if (loaded.warning) console.error(loaded.warning);

  controller = createSettingsController({
    file: settingsFile,
    initial: loaded.settings,
    globalShortcut,
    onQuickAsk: () => windows.toggleQuickAsk(),
    setAutostart,
    onChange: (current, previous) => {
      if (trayHandle) trayHandle.refresh();
      if (current.address !== previous.address) closeFolder();
      if (windows && isPageBridgeChanged(current, previous)) windows.reloadMain();
      if (artyLink && turnedOnLinkingByItself(current, previous)) tryLinkingByItself();
    },
  });
  const linkOfferFile = offerFile(app.getPath('appData'));
  artyLink = createArtyLink({
    getSettings: () => controller.get(),
    setToken: (token, options) => controller.setArtyToken(token, options),
    readOffer: () => readOffer(linkOfferFile),
  });
  windows = createWindowManager({ electron, controller, pagesDir: PAGES_DIR, preloadPath: PRELOAD_PATH, webPreloadPath: WEB_PRELOAD_PATH, iconPath: ICON_PATH, onMainLeft: closeFolder });
  folderSession = createFolderWork();
  artyParts = createArtyWork();

  installStarfireSession();
  installLocalSession();
  registerIpc({
    ipcMain,
    controller,
    isLocalSender,
    isSettingsSender,
    describeKey: acceleratorFromKeyEvent,
    actions: {
      shortcutProblem: () => controller.shortcutProblem(),
      submitQuickAsk: (text) => windows.submitQuickAsk(text),
      hideQuickAsk: () => windows.hideQuickAsk(),
      openConnect: (mode) => windows.showConnect(mode),
      retry: () => windows.retry(),
      closeConnect: () => windows.closeConnect(),
      linkStatus: () => artyLink.status(),
      linkPair: (code) => artyLink.pair(code),
      linkUnpair: () => artyLink.unpair(),
      linkTry: (sender) => (windows.consumeGesture(sender) ? artyLink.tryLink() : TRY_NEEDS_A_CLICK),
      artyView: () => artyParts.view(),
      artySwitch: (sender, isOn) => (isOn ? afterArtyClick(sender, artyParts.turnOn) : artyParts.turnOff()),
      artyRemove: (sender) => afterArtyClick(sender, artyParts.remove),
      artyAllow: (sender, use, mode) => afterArtyClick(sender, () => artyParts.allow(use, mode)),
      artyStop: (use) => artyParts.stopUse(use),
      artySetup: (sender, values) => afterArtyClick(sender, () => artyParts.saveSetup(values)),
      artyTest: (sender) => afterArtyClick(sender, artyParts.testSetup),
      artyRemoveKey: (sender) => afterArtyClick(sender, artyParts.removeKey),
      artyTold: showArtyTold,
      connected: () => setTimeout(() => {
        windows.closeConnect();
        windows.showMain();
      }, CONNECTED_PAUSE_MS),
    },
  });

  registerWebBridge({ ipcMain, controller, artyLink, isMainWindow: (event) => windows.isMainContents(event.sender) });
  registerVersionAnswer({ ipcMain, controller, isMainWindow: (event) => windows.isMainContents(event.sender), version: app.getVersion() });
  registerReplyNotice({ ipcMain, controller, isMainWindow: (event) => windows.isMainContents(event.sender), onReplyReady: showReplyNotice });
  registerFilesBridge({
    ipcMain, controller, folder: folderSession, isMainWindow: (event) => windows.isMainContents(event.sender),
    consumeGesture: (contents) => windows.consumeGesture(contents),
  });

  registerArtyBridge({
    ipcMain, controller, isMainWindow: (event) => windows.isMainContents(event.sender),
    consumeGesture: (contents) => windows.consumeGesture(contents),
    getState: () => artyParts.view().state,
    openSettings: () => windows.showSettings(),
  });

  const registered = controller.start();
  if (!registered.ok) console.error(registered.error);
  if (loaded.settings.startWithSystem) {
    try {
      setAutostart(true);
    } catch (error) {
      console.error(`Could not refresh the start-with-the-PC entry: ${error.message}`);
    }
  }

  tryLinkingByItself();
  setInterval(tryLinkingByItself, AUTO_LINK_EVERY_MS);

  buildMenu();
  trayHandle = createTray({
    Tray,
    Menu,
    nativeImage,
    iconPath: TRAY_ICON_PATH,
    templateIconPath: TRAY_TEMPLATE_ICON_PATH,
    artyLines: () => artyLines(artyParts.view(), artyParts.stopAllUses),
    toolTip: () => artyToolTip(artyParts.view()),
    shortcutLabel: () => (controller.shortcutProblem() ? '' : controller.get().shortcut),
    actions: {
      open: () => windows.showMain(),
      quickAsk: () => windows.showQuickAsk(),
      settings: () => windows.showSettings(),
      quit: () => app.quit(),
    },
  });

  artyParts.start();

  const launch = parseLaunchArgs(process.argv);
  if (launch.quickAsk) windows.showQuickAsk();
  else if (!isHiddenLaunch({ argv: process.argv, platform: process.platform, app }) || !controller.get().address) windows.showMain();
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  registerDockActivate({ app, platform: process.platform, getWindows: () => windows });
  app.on('second-instance', (event, argv) => handleLaunch(argv));
  app.on('before-quit', () => windows && windows.markQuitting());
  app.on('window-all-closed', () => {});
  app.on('will-quit', stopWorkBeforeQuitting);
  app.on('will-quit', () => globalShortcut.unregisterAll());
  app.whenReady().then(startApp).catch((error) => {
    console.error(`starfire could not start: ${error.stack || error.message}`);
    app.exit(1);
  });
}
