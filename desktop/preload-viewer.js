const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('starfireViewer', {
  about: () => ipcRenderer.invoke('starfire-viewer:about'),
  list: (place) => ipcRenderer.invoke('starfire-viewer:list', String(place)),
  read: (place) => ipcRenderer.invoke('starfire-viewer:read', String(place)),
});
