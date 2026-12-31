const { contextBridge, ipcRenderer } = require('electron');

function call(channel, payload) {
  return ipcRenderer.invoke(channel, payload);
}

contextBridge.exposeInMainWorld('starfireDesktop', {
  getSettings: () => call('starfire:get-settings'),
  saveSettings: (patch) => call('starfire:save-settings', patch),
  connect: (address, allowInsecure) => call('starfire:connect', { address, allowInsecure }),
  describeKey: (event) => call('starfire:describe-key', {
    code: event.code,
    ctrlKey: event.ctrlKey,
    altKey: event.altKey,
    shiftKey: event.shiftKey,
    metaKey: event.metaKey,
  }),
  sendQuickAsk: (text) => call('starfire:quick-ask-send', text),
  hideQuickAsk: () => call('starfire:quick-ask-hide'),
  changeAddress: () => call('starfire:change-address'),
  retry: () => call('starfire:retry'),
  cancelConnect: () => call('starfire:cancel-connect'),
  linkStatus: () => call('starfire:link-status'),
  linkPair: (code) => call('starfire:link-pair', { code }),
  linkUnpair: () => call('starfire:link-unpair'),
  linkTry: () => call('starfire:link-try'),
  artyView: () => call('starfire:arty-view'),
  artySwitch: (isOn) => call('starfire:arty-switch', isOn === true),
  artyRemove: () => call('starfire:arty-remove'),
  artyAllow: (use, mode) => call('starfire:arty-allow', { use, mode }),
  artyStop: (use) => call('starfire:arty-stop', use),
  artySetup: (address, voice, key) => call('starfire:arty-setup', { address, voice, key }),
  artyTest: () => call('starfire:arty-test'),
  artyRemoveKey: () => call('starfire:arty-remove-key'),
  artyTold: (isShown) => call('starfire:arty-told', isShown === true),
  onShown: (callback) => ipcRenderer.on('starfire:shown', () => callback()),
});
