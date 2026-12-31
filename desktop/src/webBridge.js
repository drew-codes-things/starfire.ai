const WEB_CHANNELS = {
  allowed: 'starfire-web:allowed',
  unlinked: 'starfire-web:unlinked',
  status: 'starfire-web:status',
  look: 'starfire-web:look',
  open: 'starfire-web:open',
  control: 'starfire-web:control',
};

const VERSION_CHANNEL = 'starfire-web:version';
const NOTICE_CHANNELS = {
  offered: 'starfire-web:reply-notice',
  ready: 'starfire-web:reply-ready',
};
const FILES_CHANNELS = {
  offered: 'starfire-web:files',
  open: 'starfire-web:files-open',
  ask: 'starfire-web:files-ask',
  stop: 'starfire-web:files-stop',
  close: 'starfire-web:files-close',
  event: 'starfire-web:files-event',
};
const ARTY_CHANNELS = {
  offered: 'starfire-web:arty',
  state: 'starfire-web:arty-state',
  settings: 'starfire-web:arty-settings',
};
const FILES_OPEN_FIELDS = ['endpointId', 'model'];
const FILES_ASK_FIELDS = ['text', 'endpointId', 'model', 'mode'];
const LOOK_FIELDS = ['app'];
const OPEN_FIELDS = ['url', 'browser'];
const CONTROL_FIELDS = ['action', 'arguments'];

function isBridgeOffered(settings) {
  return settings.artyLink === true && settings.artyToken !== '';
}

function originOf(value) {
  try {
    return new URL(value).origin;
  } catch (error) {
    return '';
  }
}

function isStarfirePage(frame, address) {
  if (!frame || frame.parent || typeof frame.url !== 'string' || address === '') return false;
  const origin = originOf(frame.url);
  return origin !== '' && origin !== 'null' && origin === originOf(address);
}

function refuseLook(error) {
  return { ok: false, reason: 'bad_request', error };
}

function isTextRequest(request, fields) {
  if (request === null || typeof request !== 'object' || Array.isArray(request)) return false;
  const keys = Object.keys(request);
  return keys.length === fields.length && fields.every((field) => keys.includes(field) && typeof request[field] === 'string');
}

function isLookRequest(request) {
  return isTextRequest(request, LOOK_FIELDS);
}

function isOpenRequest(request) {
  return isTextRequest(request, OPEN_FIELDS);
}

function isControlRequest(request) {
  if (request === null || typeof request !== 'object' || Array.isArray(request)) return false;
  const keys = Object.keys(request);
  const args = request.arguments;
  return keys.length === CONTROL_FIELDS.length && CONTROL_FIELDS.every((field) => keys.includes(field))
    && typeof request.action === 'string' && args !== null && typeof args === 'object' && !Array.isArray(args);
}

function pageStatus(status) {
  const connected = status.state === 'connected';
  return { connected, capabilities: connected && Array.isArray(status.capabilities) ? status.capabilities : [] };
}

function registerWebBridge({ ipcMain, controller, artyLink, isMainWindow }) {
  function isMainStarfirePage(event, settings) {
    return isMainWindow(event) && isStarfirePage(event.senderFrame, settings.address);
  }

  function maySpeak(event) {
    const settings = controller.get();
    return isBridgeOffered(settings) && isMainStarfirePage(event, settings);
  }

  function isUnlinkedStarfirePage(event) {
    const settings = controller.get();
    return !isBridgeOffered(settings) && isMainStarfirePage(event, settings);
  }

  function handle(channel, handler) {
    ipcMain.handle(channel, async (event, ...args) => {
      if (!maySpeak(event)) throw new Error(`Refused ${channel}: it did not come from the starfire page with the Arty Desktop link on.`);
      return handler(...args);
    });
  }

  ipcMain.on(WEB_CHANNELS.allowed, (event) => {
    event.returnValue = maySpeak(event);
  });
  ipcMain.on(WEB_CHANNELS.unlinked, (event) => {
    event.returnValue = isUnlinkedStarfirePage(event);
  });
  handle(WEB_CHANNELS.status, async () => pageStatus(await artyLink.status()));
  handle(WEB_CHANNELS.look, async (request) => {
    if (!isLookRequest(request)) return refuseLook('A look takes only the name of an app.');
    return artyLink.lookAtScreen(request.app);
  });
  handle(WEB_CHANNELS.open, async (request) => {
    if (!isOpenRequest(request)) return refuseLook('An open takes only a web address and a browser name.');
    return artyLink.openInBrowser(request.url, request.browser);
  });
  handle(WEB_CHANNELS.control, async (request) => {
    if (!isControlRequest(request)) return refuseLook('A step takes only an action and its values.');
    return artyLink.controlStep(request.action, request.arguments);
  });
}

function isVersionShared(settings) {
  return settings.updateNotice === true;
}

function isPageBridgeChanged(current, previous) {
  return isBridgeOffered(current) !== isBridgeOffered(previous) || isVersionShared(current) !== isVersionShared(previous);
}

function registerVersionAnswer({ ipcMain, controller, isMainWindow, version }) {
  ipcMain.on(VERSION_CHANNEL, (event) => {
    const settings = controller.get();
    const isAsked = isVersionShared(settings) && isMainWindow(event) && isStarfirePage(event.senderFrame, settings.address);
    event.returnValue = isAsked ? version : '';
  });
}

function registerReplyNotice({ ipcMain, controller, isMainWindow, onReplyReady }) {
  function isMainStarfirePage(event) {
    return isMainWindow(event) && isStarfirePage(event.senderFrame, controller.get().address);
  }

  ipcMain.on(NOTICE_CHANNELS.offered, (event) => {
    event.returnValue = isMainStarfirePage(event);
  });
  ipcMain.on(NOTICE_CHANNELS.ready, (event) => {
    if (isMainStarfirePage(event)) onReplyReady();
  });
}

function registerArtyBridge({ ipcMain, controller, isMainWindow, consumeGesture, getState, openSettings }) {
  function isMainStarfirePage(event) {
    return isMainWindow(event) && isStarfirePage(event.senderFrame, controller.get().address);
  }

  function handle(channel, handler) {
    ipcMain.handle(channel, async (event, request) => {
      if (!isMainStarfirePage(event)) throw new Error(`Refused ${channel}: it did not come from the starfire page.`);
      if (!isTextRequest(request, [])) return refuseLook('That is not a request starfire Desktop knows.');
      return handler(event);
    });
  }

  ipcMain.on(ARTY_CHANNELS.offered, (event) => {
    event.returnValue = isMainStarfirePage(event);
  });
  handle(ARTY_CHANNELS.state, () => ({ state: getState() }));
  handle(ARTY_CHANNELS.settings, (event) => {
    if (!consumeGesture(event.sender)) return { ok: false, reason: 'click', error: 'Click in this window to open the settings.' };
    openSettings();
    return { ok: true };
  });
}

function registerFilesBridge({ ipcMain, controller, isMainWindow, consumeGesture, folder }) {
  function isMainStarfirePage(event) {
    return isMainWindow(event) && isStarfirePage(event.senderFrame, controller.get().address);
  }

  function handle(channel, fields, handler) {
    ipcMain.handle(channel, async (event, request) => {
      if (!isMainStarfirePage(event)) throw new Error(`Refused ${channel}: it did not come from the starfire page.`);
      if (!isTextRequest(request, fields)) return refuseLook('That is not a request starfire Desktop knows.');
      return handler(request, event);
    });
  }

  ipcMain.on(FILES_CHANNELS.offered, (event) => {
    event.returnValue = isMainStarfirePage(event);
  });
  handle(FILES_CHANNELS.open, FILES_OPEN_FIELDS, (request, event) => (
    consumeGesture(event.sender) ? folder.open(request) : { ok: false, reason: 'click', error: 'Click in this window to open a folder.' }
  ));
  handle(FILES_CHANNELS.ask, FILES_ASK_FIELDS, (request) => folder.ask(request));
  handle(FILES_CHANNELS.stop, [], () => folder.stop());
  handle(FILES_CHANNELS.close, [], () => folder.close());
}

function sendFilesEvent({ window, address, value }) {
  if (!window || window.isDestroyed()) return;
  const frame = window.webContents.mainFrame;
  if (isStarfirePage(frame, address)) frame.send(FILES_CHANNELS.event, value);
}

module.exports = {
  WEB_CHANNELS, VERSION_CHANNEL, NOTICE_CHANNELS, FILES_CHANNELS, ARTY_CHANNELS, isBridgeOffered, isStarfirePage, isPageBridgeChanged, registerWebBridge,
  registerVersionAnswer, registerReplyNotice, registerFilesBridge, registerArtyBridge, sendFilesEvent,
};
