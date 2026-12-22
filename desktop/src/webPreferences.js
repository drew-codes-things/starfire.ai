const STARFIRE_PARTITION = 'persist:starfire';
const LOCAL_PARTITION = 'local-pages';
const FRAMES_TAKE_FOCUS_ONLY_AFTER_A_CLICK = 'BlockingFocusWithoutUserActivation';

function secureWebPreferences(extra = {}) {
  return {
    ...extra,
    contextIsolation: true,
    nodeIntegration: false,
    nodeIntegrationInSubFrames: false,
    sandbox: true,
    webSecurity: true,
    allowRunningInsecureContent: false,
    webviewTag: false,
    experimentalFeatures: false,
    enableBlinkFeatures: FRAMES_TAKE_FOCUS_ONLY_AFTER_A_CLICK,
  };
}

module.exports = { secureWebPreferences, STARFIRE_PARTITION, LOCAL_PARTITION };
