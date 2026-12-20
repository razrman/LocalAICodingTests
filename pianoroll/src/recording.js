'use strict';
// Pure helpers shared by the recording UI (renderer) and the MP3/MP4 writer
// (main process), plus the unit tests. No Electron or DOM dependencies.

const MIN_RECORDING_SEC = 0.2;

// safeFileStem turns a song name into a safe default file name (no extension).
function safeFileStem(name) {
  let s = String(name == null ? '' : name);
  s = s.replace(/\.(mid|midi|kar|smf)$/i, '');
  s = s.replace(/[\\/:*?"<>|\u0000-\u001f]/g, ' ');
  s = s.replace(/\s+/g, ' ').trim();
  s = s.replace(/^[.\s]+|[.\s]+$/g, '');
  if (s.length > 120) s = s.slice(0, 120).trim();
  return s || 'Pianoroll recording';
}

function extensionFor(mode) { return mode === 'audio' ? 'mp3' : 'mp4'; }

function defaultFileName(songName, mode) { return safeFileStem(songName) + '.' + extensionFor(mode); }

// evenSize rounds a capture size down to even width and height (H.264 4:2:0 needs even sizes).
function evenSize(width, height) {
  const w = Math.max(2, Math.floor(Number(width) || 0) & ~1);
  const h = Math.max(2, Math.floor(Number(height) || 0) & ~1);
  return { width: w, height: h };
}

function formatClock(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
}

// concatList builds an ffconcat file for captured frames [{ file, t }] (t = recorded
// seconds at capture). Each frame lasts until the next one; the last lasts until
// endSec. Frames are de-duplicated when two share a timestamp.
function concatList(frames, endSec) {
  const lines = ['ffconcat version 1.0'];
  const list = frames.filter((f, i) => i === 0 || f.t > frames[i - 1].t);
  for (let i = 0; i < list.length; i++) {
    const start = i === 0 ? 0 : list[i].t;
    const end = i + 1 < list.length ? list[i + 1].t : Math.max(endSec, start + 1 / 60);
    const dur = Math.max(0.001, end - start);
    lines.push("file '" + String(list[i].file).replace(/'/g, "'\\''") + "'");
    lines.push('duration ' + dur.toFixed(6));
  }
  if (list.length) lines.push("file '" + String(list[list.length - 1].file).replace(/'/g, "'\\''") + "'");
  return lines.join('\n') + '\n';
}

// ffmpegArgs returns the ffmpeg arguments that turn a finished capture into the output file.
function ffmpegArgs(opts) {
  const { mode, audioFile, concatFile, outFile, size } = opts;
  if (mode === 'audio') {
    return ['-hide_banner', '-nostdin', '-y', '-i', audioFile, '-vn', '-c:a', 'libmp3lame', '-b:a', '192k', '-id3v2_version', '3', outFile];
  }
  const { width, height } = evenSize(size.width, size.height);
  return ['-hide_banner', '-nostdin', '-y',
    '-f', 'concat', '-safe', '0', '-i', concatFile,
    '-i', audioFile,
    '-vf', 'scale=' + width + ':' + height + ':flags=lanczos,crop=trunc(iw/2)*2:trunc(ih/2)*2,fps=30,format=yuv420p',
    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-profile:v', 'high',
    '-c:a', 'aac', '-b:a', '192k', '-ar', '48000',
    '-af', 'apad', '-shortest',
    '-movflags', '+faststart',
    outFile];
}

// createRecordState is the small state machine behind the Record button.
// armed: whether the Record button is on (the next Play records).
// phase: idle | recording | paused | finalizing | ready
function createRecordState(initialMode = 'video') {
  let armed = false;
  let phase = 'idle';
  let mode = initialMode === 'audio' ? 'audio' : 'video';
  let recordedMode = null;
  const busy = () => phase === 'recording' || phase === 'paused' || phase === 'finalizing';
  return {
    get armed() { return armed; },
    get phase() { return phase; },
    get mode() { return mode; },
    get recordedMode() { return recordedMode; },
    get busy() { return busy(); },
    get ready() { return phase === 'ready'; },
    // clickRecord arms or disarms. Ignored while a recording is running or finalizing.
    clickRecord() {
      if (busy()) return null;
      armed = !armed;
      return armed ? 'armed' : 'disarmed';
    },
    setMode(m) {
      if (busy() || (m !== 'audio' && m !== 'video')) return false;
      mode = m;
      return true;
    },
    // playbackStarted: Play starts a song from the beginning or after Stop.
    // Returns 'start' when a new recording begins (the caller clears any old file).
    playbackStarted() {
      if (phase === 'paused') { phase = 'recording'; return 'resume'; }
      if (!armed) { if (phase === 'ready') { phase = 'idle'; return 'clear'; } return null; }
      phase = 'recording';
      recordedMode = mode;
      return 'start';
    },
    playbackResumed() {
      if (phase === 'paused') { phase = 'recording'; return 'resume'; }
      return null;
    },
    playbackPaused() {
      if (phase === 'recording') { phase = 'paused'; return 'pause'; }
      return null;
    },
    // playbackEnded: natural end or Stop. Returns 'finalize' or 'discard'.
    playbackEnded(recordedSec) {
      if (phase !== 'recording' && phase !== 'paused') return null;
      if (!(recordedSec >= MIN_RECORDING_SEC)) { phase = 'idle'; return 'discard'; }
      phase = 'finalizing';
      return 'finalize';
    },
    finalized(ok) {
      if (phase !== 'finalizing') return;
      phase = ok ? 'ready' : 'idle';
    },
    // songChanged: loading another MIDI file clears a finished recording.
    songChanged() {
      if (busy()) return null;
      if (phase === 'ready') { phase = 'idle'; return 'clear'; }
      return null;
    },
  };
}

const api = { MIN_RECORDING_SEC, safeFileStem, extensionFor, defaultFileName, evenSize, formatClock, concatList, ffmpegArgs, createRecordState };
if (typeof module !== 'undefined' && module.exports) module.exports = api;
