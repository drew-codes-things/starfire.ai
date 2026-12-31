const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('starfireCard', {
  get: () => ipcRenderer.invoke('starfire-card:get'),
  answer: (isAllowed) => ipcRenderer.invoke('starfire-card:answer', isAllowed === true),
});
