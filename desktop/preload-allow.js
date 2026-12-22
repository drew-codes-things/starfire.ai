const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('starfireAllow', {
  get: () => ipcRenderer.invoke('starfire-allow:get'),
  answer: (isAllowed) => ipcRenderer.invoke('starfire-allow:answer', isAllowed === true),
});
