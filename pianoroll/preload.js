'use strict';
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('pianoroll', {
  openMidi: () => ipcRenderer.invoke('open-midi'),
  onOpenFile: (cb) => ipcRenderer.on('open-file', (_e, file) => cb(file)),
  onMenu: (cb) => ipcRenderer.on('menu', (_e, action) => cb(action)),
  smokeResult: (result) => ipcRenderer.invoke('smoke-result', result),
  demoReady: () => ipcRenderer.invoke('demo-ready'),
});
