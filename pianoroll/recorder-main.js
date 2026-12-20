'use strict';
// MP3 / MP4 recording in the main process.
//
// Video: the whole window is captured with webContents.beginFrameSubscription,
// which reads frames straight from Chromium's compositor (no macOS Screen
// Recording permission, works the same on Windows). Frames are saved as JPEGs
// with the recorded time they arrived.
// Audio: the renderer records the WebAudio master output (dry + reverb) with
// MediaRecorder and sends the chunks here.
// When playback ends, the bundled ffmpeg (ffmpeg-static) writes H.264/AAC .mp4
// or MP3 .mp3 into a temp folder; Download copies it where the user chooses.

const { app, dialog } = require('electron');
const fs = require('fs');
const path = require('path');
const { spawn } = require('child_process');
const R = require('./src/recording');

let win = null;
let session = null; // current capture
let ready = null;   // finished file { file, mode, name }

function ffmpegPath() {
  let p = require('ffmpeg-static');
  if (!p) throw new Error('The bundled ffmpeg is not available on this platform.');
  // Inside a packaged app the binary is unpacked next to app.asar.
  return p.replace('app.asar' + path.sep, 'app.asar.unpacked' + path.sep);
}

function tempRoot() {
  const dir = path.join(app.getPath('temp'), 'pianoroll-recordings');
  fs.mkdirSync(dir, { recursive: true });
  return dir;
}

function rmrf(dir) { if (dir) fs.rm(dir, { recursive: true, force: true }, () => {}); }

function runFfmpeg(args) {
  return new Promise((resolve, reject) => {
    const child = spawn(ffmpegPath(), args, { windowsHide: true });
    let err = '';
    child.stderr.on('data', (d) => { err += d; if (err.length > 20000) err = err.slice(-20000); });
    child.on('error', reject);
    child.on('close', (code) => code === 0 ? resolve() : reject(new Error('ffmpeg exited with ' + code + ': ' + err.slice(-1500))));
  });
}

function now() { return performance.now() / 1000; }

function recordedSeconds(s) {
  if (!s) return 0;
  return s.activeSec + (s.runningSince != null ? now() - s.runningSince : 0);
}

function startCapture(opts) {
  discardSession();
  clearReady();
  const mode = opts && opts.mode === 'audio' ? 'audio' : 'video';
  const dir = fs.mkdtempSync(path.join(tempRoot(), 'take-'));
  const s = session = {
    mode, dir, frames: [], writes: [], audioParts: [], size: null,
    activeSec: 0, runningSince: now(), paused: false, subscribed: false, count: 0,
    name: (opts && opts.songName) || '',
  };
  if (mode === 'video' && win && !win.isDestroyed()) {
    s.subscribed = true;
    win.webContents.beginFrameSubscription(false, (image) => {
      if (session !== s || s.paused) return;
      const t = recordedSeconds(s);
      const size = image.getSize();
      if (!size.width || !size.height) return;
      if (!s.size) s.size = size;
      const file = 'f' + String(s.count++).padStart(6, '0') + '.jpg';
      const jpg = image.toJPEG(92);
      s.frames.push({ file, t, size });
      s.writes.push(fs.promises.writeFile(path.join(s.dir, file), jpg));
    });
  }
  return { ok: true, mode };
}

function pauseCapture() {
  const s = session;
  if (!s || s.paused) return;
  s.activeSec += now() - s.runningSince;
  s.runningSince = null;
  s.paused = true;
}

function resumeCapture() {
  const s = session;
  if (!s || !s.paused) return;
  s.paused = false;
  s.runningSince = now();
}

function stopFrames(s) {
  if (s.subscribed && win && !win.isDestroyed()) {
    try { win.webContents.endFrameSubscription(); } catch (e) { /* ignore */ }
  }
  s.subscribed = false;
}

function discardSession() {
  const s = session;
  if (!s) return;
  stopFrames(s);
  session = null;
  Promise.allSettled(s.writes).then(() => rmrf(s.dir));
}

function clearReady() {
  if (ready) { const d = path.dirname(ready.file); ready = null; rmrf(d); }
}

async function finishCapture(opts) {
  const s = session;
  if (!s) return { ok: false, error: 'No recording in progress.' };
  const endSec = recordedSeconds(s);
  stopFrames(s);
  session = null;
  if (opts && opts.discard) {
    await Promise.allSettled(s.writes);
    rmrf(s.dir);
    return { ok: false, discarded: true };
  }
  try {
    await Promise.all(s.writes);
    let audioFile = path.join(s.dir, 'audio.webm');
    fs.writeFileSync(audioFile, Buffer.concat(s.audioParts));
    if (!s.audioParts.length) throw new Error('No audio was captured.');
    // Put back silence that MediaRecorder left out while the AudioContext was
    // suspended, so the sound stays lined up with the picture.
    const gaps = R.audioGaps(opts && opts.sync);
    if (gaps.length) {
      const rawWav = path.join(s.dir, 'audio.wav');
      const fixedWav = path.join(s.dir, 'audio-synced.wav');
      await runFfmpeg(['-hide_banner', '-nostdin', '-y', '-i', audioFile, '-ac', '2', '-ar', '48000', '-c:a', 'pcm_s16le', rawWav]);
      fs.writeFileSync(fixedWav, R.insertSilenceWav(fs.readFileSync(rawWav), gaps));
      audioFile = fixedWav;
    }
    const ext = R.extensionFor(s.mode);
    const outFile = path.join(s.dir, R.defaultFileName(s.name, s.mode));
    let args;
    if (s.mode === 'audio') {
      args = R.ffmpegArgs({ mode: 'audio', audioFile, outFile });
    } else {
      if (!s.frames.length) throw new Error('No video frames were captured.');
      // Use the most common frame size (the window may be resized mid-recording).
      const counts = new Map();
      for (const f of s.frames) { const k = f.size.width + 'x' + f.size.height; counts.set(k, (counts.get(k) || 0) + 1); }
      const best = [...counts.entries()].sort((a, b) => b[1] - a[1])[0][0].split('x').map(Number);
      const size = R.evenSize(best[0], best[1]);
      const concatFile = path.join(s.dir, 'frames.ffconcat');
      fs.writeFileSync(concatFile, R.concatList(s.frames, endSec));
      args = R.ffmpegArgs({ mode: 'video', audioFile, concatFile, outFile, size });
    }
    await runFfmpeg(args);
    // Drop the intermediate frames to free disk space.
    for (const f of s.frames) fs.promises.unlink(path.join(s.dir, f.file)).catch(() => {});
    clearReady();
    ready = { file: outFile, mode: s.mode, name: path.basename(outFile) };
    return { ok: true, mode: s.mode, name: ready.name, recordedSec: endSec, frames: s.frames.length, bytes: fs.statSync(outFile).size };
  } catch (e) {
    rmrf(s.dir);
    return { ok: false, error: String((e && e.message) || e) };
  }
}

function addAudio(buf) {
  if (session && buf) session.audioParts.push(Buffer.from(buf));
}

async function saveReady(parent) {
  if (!ready) return { ok: false, error: 'No recording is ready.' };
  const ext = R.extensionFor(ready.mode);
  if (process.env.PIANOROLL_RECORD_TEST && process.env.PIANOROLL_SAVE_TO) {
    // Automated test: save straight to the given path instead of opening the dialog.
    fs.copyFileSync(ready.file, process.env.PIANOROLL_SAVE_TO);
    return { ok: true, path: process.env.PIANOROLL_SAVE_TO, defaultName: ready.name };
  }
  const res = await dialog.showSaveDialog(parent, {
    title: 'Save ' + ext.toUpperCase() + ' Recording',
    defaultPath: path.join(app.getPath('downloads'), ready.name),
    filters: [ext === 'mp3' ? { name: 'MP3 Audio', extensions: ['mp3'] } : { name: 'MP4 Video', extensions: ['mp4'] }],
  });
  if (res.canceled || !res.filePath) return { ok: false, canceled: true };
  let target = res.filePath;
  if (path.extname(target).toLowerCase() !== '.' + ext) target += '.' + ext;
  fs.copyFileSync(ready.file, target);
  return { ok: true, path: target };
}

function cleanupAll() {
  discardSession();
  clearReady();
  rmrf(path.join(app.getPath('temp'), 'pianoroll-recordings'));
}

function register(ipcMain, getWindow) {
  win = getWindow();
  const refresh = () => { win = getWindow(); };
  ipcMain.handle('record-start', (_e, opts) => { refresh(); return startCapture(opts || {}); });
  ipcMain.handle('record-pause', () => pauseCapture());
  ipcMain.handle('record-resume', () => resumeCapture());
  ipcMain.handle('record-audio', (_e, buf) => addAudio(buf));
  ipcMain.handle('record-finish', (_e, opts) => finishCapture(opts || {}));
  ipcMain.handle('record-discard', () => { discardSession(); });
  ipcMain.handle('record-clear', () => { discardSession(); clearReady(); });
  ipcMain.handle('record-status', () => ({ recording: !!session, recordedSec: recordedSeconds(session), ready: ready ? { mode: ready.mode, name: ready.name } : null }));
  ipcMain.handle('record-save', () => { refresh(); return saveReady(win); });
  // Test hook: copy the finished recording to a path (only when running the record test).
  ipcMain.handle('record-test-copy', (_e, target) => {
    if (!process.env.PIANOROLL_RECORD_TEST || !ready) return null;
    fs.copyFileSync(ready.file, target);
    return target;
  });
  app.on('will-quit', cleanupAll);
}

module.exports = { register, ffmpegPath };
