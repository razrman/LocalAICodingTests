'use strict';
// Pianoroll desktop app: main process.
// Everything is local. The renderer is served from the app bundle over a
// private app:// scheme so fetch() can read the bundled MIDI library and
// soundfont samples with no network and no server.

const { app, BrowserWindow, Menu, dialog, ipcMain, protocol, net, shell } = require('electron');
const path = require('path');
const fs = require('fs');
const { pathToFileURL } = require('url');
const recorder = require('./recorder-main');

const ROOT = __dirname;
const ALLOWED = ['renderer', 'gen', 'assets'];
const MAX_MIDI_BYTES = 16 << 20;

protocol.registerSchemesAsPrivileged([
  { scheme: 'app', privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true, stream: true } },
]);

const smokeOut = process.env.PIANOROLL_SMOKE || '';
const shotOut = process.env.PIANOROLL_SCREENSHOT || '';
let win = null;
let pendingOpen = [];

// resolveAsset maps app://pianoroll/<dir>/<file> to a file inside the app.
function resolveAsset(urlString) {
  const u = new URL(urlString);
  if (u.host !== 'pianoroll') return null;
  let rel;
  try {
    rel = decodeURIComponent(u.pathname).replace(/^\/+/, '');
  } catch (e) {
    return null;
  }
  const norm = path.normalize(rel);
  if (norm.startsWith('..') || path.isAbsolute(norm)) return null;
  const top = norm.split(path.sep)[0];
  if (!ALLOWED.includes(top)) return null;
  return path.join(ROOT, norm);
}

function registerProtocol() {
  protocol.handle('app', async (req) => {
    const file = resolveAsset(req.url);
    if (!file || !fs.existsSync(file)) return new Response('not found', { status: 404 });
    return net.fetch(pathToFileURL(file).toString());
  });
}

function readMidi(file) {
  const st = fs.statSync(file);
  if (st.size > MAX_MIDI_BYTES) throw new Error('That file is larger than 16 MB, too big for a MIDI file.');
  const bytes = fs.readFileSync(file);
  return { name: path.basename(file), path: file, bytes: new Uint8Array(bytes.buffer, bytes.byteOffset, bytes.byteLength) };
}

function sendOpen(file) {
  if (!win || win.webContents.isLoading()) {
    pendingOpen.push(file);
    return;
  }
  try {
    win.webContents.send('open-file', readMidi(file));
    app.addRecentDocument(file);
  } catch (e) {
    dialog.showErrorBox('Could not open MIDI file', String(e.message || e));
  }
}

async function openDialog() {
  if (!win) return null;
  const res = await dialog.showOpenDialog(win, {
    title: 'Open MIDI File',
    properties: ['openFile'],
    filters: [{ name: 'MIDI Files', extensions: ['mid', 'midi', 'kar', 'smf'] }, { name: 'All Files', extensions: ['*'] }],
  });
  if (res.canceled || !res.filePaths.length) return null;
  app.addRecentDocument(res.filePaths[0]);
  return readMidi(res.filePaths[0]);
}

function menuSend(action) { if (win) win.webContents.send('menu', action); }

function buildMenu() {
  const isMac = process.platform === 'darwin';
  const template = [
    ...(isMac ? [{ role: 'appMenu' }] : []),
    {
      label: 'File',
      submenu: [
        { label: 'Open MIDI File…', accelerator: 'CmdOrCtrl+O', click: () => menuSend('open') },
        ...(isMac ? [{ role: 'recentDocuments', submenu: [{ role: 'clearRecentDocuments' }] }] : []),
        { type: 'separator' },
        isMac ? { role: 'close' } : { role: 'quit' },
      ],
    },
    {
      label: 'Playback',
      submenu: [
        { label: 'Play / Pause', accelerator: 'CmdOrCtrl+P', click: () => menuSend('toggle') },
        { label: 'Stop (Rewind)', accelerator: 'CmdOrCtrl+.', click: () => menuSend('stop') },
        { type: 'separator' },
        { label: 'Back 5 Seconds', accelerator: 'CmdOrCtrl+Left', click: () => menuSend('back') },
        { label: 'Forward 5 Seconds', accelerator: 'CmdOrCtrl+Right', click: () => menuSend('forward') },
      ],
    },
    { role: 'viewMenu' },
    { role: 'windowMenu' },
    {
      role: 'help',
      submenu: [
        { label: 'About the Music and Sounds', click: () => menuSend('about') },
        { label: 'Pianoroll Source', click: () => shell.openExternal('https://github.com/razrman/LocalAICodingTests/tree/main/pianoroll') },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function createWindow() {
  win = new BrowserWindow({
    width: 1320,
    height: 860,
    minWidth: 980,
    minHeight: 640,
    title: 'Pianoroll',
    backgroundColor: '#15171c',
    show: !process.env.PIANOROLL_HIDDEN,
    webPreferences: {
      preload: path.join(ROOT, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      autoplayPolicy: 'no-user-gesture-required',
      backgroundThrottling: false,
    },
  });
  const q = smokeOut ? '?smoke=1' : process.env.PIANOROLL_RECORD_TEST ? '?recordtest=' + encodeURIComponent(process.env.PIANOROLL_RECORD_TEST) + '&recordout=' + encodeURIComponent(process.env.PIANOROLL_RECORD_OUT || '') : shotOut ? '?demo=1' : '';
  win.loadURL('app://pianoroll/renderer/index.html' + q);
  win.webContents.on('did-finish-load', () => {
    const files = pendingOpen;
    pendingOpen = [];
    for (const f of files) sendOpen(f);
  });
  if (process.env.PIANOROLL_LOG) {
    win.webContents.on('did-fail-load', (_e, code, desc, url) => console.log('[load failed]', code, desc, url));
    win.webContents.on('did-finish-load', () => console.log('[loaded]', win.webContents.getURL()));
    win.webContents.on('render-process-gone', (_e, d) => console.log('[renderer gone]', d.reason));
  }
  win.webContents.on('console-message', (e) => {
    if (process.env.PIANOROLL_LOG) console.log('[renderer]', e.level, e.message);
  });
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https:\/\//.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  win.on('closed', () => { win = null; });
}

ipcMain.handle('open-midi', () => openDialog());
recorder.register(ipcMain, () => win);

ipcMain.handle('smoke-result', async (_e, result) => {
  if (!smokeOut) return;
  fs.writeFileSync(smokeOut, JSON.stringify(result, null, 2));
  setTimeout(() => app.quit(), 100);
});

ipcMain.handle('demo-ready', async () => {
  if (!shotOut || !win) return;
  const img = await win.webContents.capturePage();
  fs.writeFileSync(shotOut, img.toPNG());
  if (process.env.PIANOROLL_EXIT_AFTER_SHOT) setTimeout(() => app.quit(), 100);
});

// macOS: a .mid opened from Finder or dropped on the Dock icon.
app.on('open-file', (event, file) => {
  event.preventDefault();
  sendOpen(file);
});

app.whenReady().then(() => {
  registerProtocol();
  buildMenu();
  createWindow();
  for (const arg of process.argv.slice(app.isPackaged ? 1 : 2)) {
    if (/\.(mid|midi|kar|smf)$/i.test(arg) && fs.existsSync(arg)) sendOpen(path.resolve(arg));
  }
  app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });
});

// Record test: the renderer reports its result here.
ipcMain.handle('record-test-done', async (_e, result) => {
  const out = process.env.PIANOROLL_RECORD_RESULT;
  if (out) fs.writeFileSync(out, JSON.stringify(result, null, 2));
  if (shotOut && win) {
    const img = await win.webContents.capturePage();
    fs.writeFileSync(shotOut, img.toPNG());
  }
  setTimeout(() => app.quit(), 100);
});

app.on('window-all-closed', () => app.quit());
