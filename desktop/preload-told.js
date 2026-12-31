const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('starfireTold', {
  get: () => ipcRenderer.invoke('starfire-told:get'),
  hide: () => ipcRenderer.invoke('starfire-told:hide'),
  onChanged: (callback) => ipcRenderer.on('starfire-told:changed', () => callback()),
});
