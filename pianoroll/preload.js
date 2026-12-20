'use strict';
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('pianoroll', {
  openMidi: () => ipcRenderer.invoke('open-midi'),
  onOpenFile: (cb) => ipcRenderer.on('open-file', (_e, file) => cb(file)),
  onMenu: (cb) => ipcRenderer.on('menu', (_e, action) => cb(action)),
  smokeResult: (result) => ipcRenderer.invoke('smoke-result', result),
  demoReady: () => ipcRenderer.invoke('demo-ready'),
  recordStart: (opts) => ipcRenderer.invoke('record-start', opts),
  recordPause: () => ipcRenderer.invoke('record-pause'),
  recordResume: () => ipcRenderer.invoke('record-resume'),
  recordAudio: (buf) => ipcRenderer.invoke('record-audio', buf),
  recordFinish: (opts) => ipcRenderer.invoke('record-finish', opts),
  recordDiscard: () => ipcRenderer.invoke('record-discard'),
  recordClear: () => ipcRenderer.invoke('record-clear'),
  recordStatus: () => ipcRenderer.invoke('record-status'),
  recordSave: () => ipcRenderer.invoke('record-save'),
  recordTestCopy: (target) => ipcRenderer.invoke('record-test-copy', target),
  recordTestDone: (result) => ipcRenderer.invoke('record-test-done', result),
});
