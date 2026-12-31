const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('starfireSign', {
  get: () => ipcRenderer.invoke('starfire-sign:get'),
  stop: () => ipcRenderer.invoke('starfire-sign:stop'),
  onChanged: (callback) => ipcRenderer.on('starfire-sign:changed', () => callback()),
  onAsked: (callback) => ipcRenderer.on('starfire-sign:ask', () => callback()),
  seen: () => ipcRenderer.invoke('starfire-sign:seen'),
});
