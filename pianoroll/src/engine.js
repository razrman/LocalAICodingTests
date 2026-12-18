'use strict';
// PianorollV2's player, ported from models/gnl/PianorollV2.nlogox (GoNetLogo)
// to plain JavaScript. The procedure names in the comments are the model's.
//
// Musical time follows a clock, not a frame counter: step() adds the time
// since the previous step, scaled by the tempo, and schedules the next 0.15
// seconds of notes as sound events with a delay, so the audio clock (not the
// frame rate) starts each note. The events are the same ones GoNetLogo's
// sound extension sends to the browser, and src/vendor/sound.ts plays them.

const { reporters, expressionAt } = require('./midi');
const { GM_INSTRUMENTS, instrumentNumber } = require('./instruments');

// World geometry from the model's view: pxcor -21..110, pycor 0..68.
const WORLD = { minPxcor: -21, maxPxcor: 110, minPycor: 0, maxPycor: 68 };
const KEY_MAX = 106; // xcor of MIDI 127
const SUSTAIN_COL = 108;
const SOFT_COL = 109;
const SOST_COL = 110;
const PLAY_HORIZON = 0.15; // wall-clock seconds scheduled ahead (play-horizon); short so tempo, volume and instrument changes take effect quickly
const DRUM_KIT = 'STANDARD DRUM KIT';
const FROM_FILE = 'from file';

// NetLogo colors the model uses for tracks (track-color / track-color-name).
const TRACK_COLORS = [15, 25, 45, 65, 85, 105, 115, 125, 135, 55, 75, 95];
const TRACK_COLOR_NAMES = ['red', 'orange', 'yellow', 'lime', 'cyan', 'blue', 'violet', 'magenta', 'pink', 'green', 'turquoise', 'sky'];
// NetLogo base colors (the "+5" shade of each hue), as RGB.
const NETLOGO_RGB = {
  15: [215, 50, 41], 25: [241, 106, 21], 45: [237, 237, 49], 55: [89, 176, 60], 65: [44, 209, 59],
  75: [29, 159, 120], 85: [84, 196, 196], 95: [45, 141, 190], 105: [52, 93, 169], 115: [124, 80, 164],
  125: [167, 27, 106], 135: [224, 127, 150],
};
const PEDAL_RGB = { sustain: NETLOGO_RGB[55], soft: NETLOGO_RGB[85], sostenuto: [241, 106, 21] };

function trackColor(track) { return TRACK_COLORS[((track % TRACK_COLORS.length) + TRACK_COLORS.length) % TRACK_COLORS.length]; }
function trackColorName(track) { return TRACK_COLOR_NAMES[((track % TRACK_COLOR_NAMES.length) + TRACK_COLOR_NAMES.length) % TRACK_COLOR_NAMES.length]; }
function blackKey(pitch) { const n = ((pitch % 12) + 12) % 12; return n === 1 || n === 3 || n === 6 || n === 8 || n === 10; }
function clamp(v, lo, hi) { return v < lo ? lo : v > hi ? hi : v; }
// NetLogo's round: halves go up.
function nlRound(v) { return Math.floor(v + 0.5); }

const DEFAULTS = {
  tempoScale: 1, volume: 100, lookAhead: 5,
  reverb: true, reverbLevel: 30, vibrato: true, vibratoDepth: 50,
  instrument: FROM_FILE,
};

class Player {
  constructor(opts = {}) {
    this.now = opts.now || (() => Date.now() / 1000);
    this.settings = Object.assign({}, DEFAULTS, opts.settings || {});
    this.out = [];
    this.reset();
    this.sentReverb = null;
    this.sentVibrato = null;
    this.syncEffects();
  }

  // setup
  reset() {
    this.song = null;
    this.songName = '';
    this.loaded = false;
    this.playing = false;
    this.running = false; // the forever play button is down
    this.resound = false;
    this.songTime = 0;
    this.clockMark = this.now();
    this.doneIndex = 0;
    this.nextDue = 0;
    this.nextControl = 0;
    this.songEnd = 0;
    this.restart = false;
    this.atEnd = false;
    this.trackOverrides = new Array(32).fill(FROM_FILE);
    this.songNotes = [];
    this.songPrograms = [];
    this.songExpression = [];
    this.songControls = [];
    this.songPedals = [];
    this.songTracks = [];
    this.voiceGeneration = 0;
    this.reschedule = false;
    this.rememberSchedule();
  }

  emit(ev) { this.out.push(Object.assign({ instrument: 0, note: 0, velocity: 0, duration: 0, drum: 0 }, ev)); }

  // drain returns the sound events produced since the last call.
  drain() { const evs = this.out; this.out = []; return evs; }

  get tempo() { return this.settings.tempoScale <= 0 ? 1 : this.settings.tempoScale; }
  get horizonSec() { return this.settings.lookAhead <= 0 ? 5 : this.settings.lookAhead; }
  get noteCount() { return this.songNotes.length; }

  // set changes one control. Reverb and vibrato are sent at once, as
  // sync-reverb and sync-vibrato do on the next go.
  set(name, value) {
    if (!(name in this.settings)) throw new Error('unknown setting ' + name);
    this.settings[name] = value;
    if (name === 'instrument') this.chooseInstrument();
    this.syncEffects();
  }

  syncEffects() {
    const s = this.settings;
    const rv = (s.reverb ? 1 : 0) + ':' + clamp(Math.round(s.reverbLevel), 0, 100);
    if (rv !== this.sentReverb) {
      this.sentReverb = rv;
      this.emit({ kind: 'set-reverb', note: s.reverb ? 1 : 0, velocity: clamp(Math.round(s.reverbLevel), 0, 100) });
    }
    const vb = (s.vibrato ? 1 : 0) + ':' + clamp(Math.round(s.vibratoDepth), 0, 100);
    if (vb !== this.sentVibrato) {
      this.sentVibrato = vb;
      this.emit({ kind: 'set-vibrato', note: s.vibrato ? 1 : 0, velocity: clamp(Math.round(s.vibratoDepth), 0, 100) });
    }
  }

  // install-song
  load(song, name = '') {
    this.emit({ kind: 'stop-music' });
    const wasRunning = this.running;
    this.song = song;
    this.songName = name;
    this.songNotes = reporters.notes(song);
    this.songPrograms = reporters.notePrograms(song);
    this.songExpression = reporters.noteExpression(song);
    this.songControls = reporters.controls(song);
    this.songPedals = reporters.pedals(song);
    this.songTracks = reporters.tracks(song);
    this.doneIndex = 0;
    this.nextDue = 0;
    this.nextControl = 0;
    this.songTime = 0;
    this.playing = false;
    this.resound = false;
    this.atEnd = false;
    this.clockMark = this.now();
    this.loaded = true;
    this.trackOverrides = new Array(32).fill(FROM_FILE);
    this.setSongEnd();
    this.preloadSong();
    this.rememberSchedule();
    // load-selected sets restart?, so a running play loop starts the new song.
    this.restart = true;
    this.running = wasRunning;
  }

  setSongEnd() {
    this.songEnd = 0;
    for (let i = 0; i < this.songNotes.length; i++) {
      const e = this.noteEnd(i);
      if (e > this.songEnd) this.songEnd = e;
    }
  }

  // preload-song
  preloadSong() {
    const names = [];
    for (const p of this.songPrograms) if (!names.includes(p)) names.push(p);
    if (!names.includes('DRUMS')) names.push('DRUMS');
    for (const n of names) this.preloadName(n);
  }

  preloadName(name) {
    if (name === 'DRUMS' || name === DRUM_KIT) { this.emit({ kind: 'preload', drum: -1 }); return; }
    const n = instrumentNumber(name);
    if (n != null) this.emit({ kind: 'preload', instrument: n });
  }

  noteEnd(i) { const n = this.songNotes[i]; return n[0] + n[1]; }

  // play: press the forever button.
  play() {
    if (!this.loaded) return false;
    this.running = true;
    this.go();
    return true;
  }

  // pause
  pause() {
    this.emit({ kind: 'stop-music' });
    if (this.playing) this.resound = true;
    this.playing = false;
    this.running = false;
  }

  toggle() { if (this.running) this.pause(); else this.play(); }

  // rewind-music, as Stop.
  stop() {
    this.running = false;
    this.rewindMusic();
  }

  rewindMusic() {
    this.emit({ kind: 'stop-music' });
    this.songTime = 0;
    this.playing = false;
    this.resound = false;
    this.atEnd = false;
    this.clockMark = this.now();
    this.doneIndex = 0;
    this.nextDue = 0;
    this.nextControl = 0;
  }

  // seek moves the playhead (a standalone extra). Scheduled sound is
  // silenced and the next step plays again from the new song time.
  seek(t) {
    if (!this.loaded) return;
    this.emit({ kind: 'stop-music' });
    this.songTime = clamp(t, 0, Math.max(0, this.songEnd));
    this.atEnd = false;
    this.restart = false;
    this.clockMark = this.now();
    this.doneIndex = 0;
    this.advanceDone();
    this.resound = true;
  }

  // step runs one frame and returns the sound events to play.
  step() {
    this.go();
    return this.drain();
  }

  // go: one frame of the forever button.
  go() {
    this.syncEffects();
    if (!this.running) return;
    if (this.restart || this.atEnd) {
      this.rewindMusic();
      this.restart = false;
    }
    if (this.loaded) {
      const now = this.now();
      if (!this.playing) {
        this.playing = true;
        this.clockMark = now;
      } else {
        let dt = now - this.clockMark;
        this.clockMark = now;
        if (dt < 0) dt = 0;
        this.songTime += dt * this.tempo;
      }
      if (this.songEnd > 0 && this.songTime >= this.songEnd) {
        this.emit({ kind: 'stop-music' });
        this.playing = false;
        this.atEnd = true;
        this.running = false;
        return;
      }
      this.advanceDone();
      this.playDue();
    }
  }

  // The first half of refresh-roll: notes that have passed the keys.
  advanceDone() {
    while (this.doneIndex < this.songNotes.length && this.noteEnd(this.doneIndex) < this.songTime - 0.05) this.doneIndex++;
  }

  rememberSchedule() {
    this.schedTempo = this.tempo;
    this.schedVolume = this.settings.volume;
    this.schedVoice = this.voiceGeneration;
  }

  scheduleDirty() {
    return this.schedTempo !== this.tempo || this.schedVolume !== this.settings.volume || this.schedVoice !== this.voiceGeneration;
  }

  rewindCursors() {
    this.nextDue = this.doneIndex;
    while (this.nextDue < this.songNotes.length && this.noteEnd(this.nextDue) < this.songTime - 0.02) this.nextDue++;
    this.nextControl = 0;
    while (this.nextControl < this.songControls.length && this.songControls[this.nextControl][0] < this.songTime - 0.02) this.nextControl++;
  }

  playDue() {
    if (this.songNotes.length === 0) return;
    if (this.scheduleDirty()) {
      this.emit({ kind: 'stop-music' });
      this.reschedule = true;
      this.rememberSchedule();
    }
    if (this.resound || this.reschedule) {
      this.resound = false;
      this.reschedule = false;
      this.rewindCursors();
    }
    const horizon = this.songTime + PLAY_HORIZON * this.tempo;
    while (this.nextDue < this.songNotes.length && this.songNotes[this.nextDue][0] <= horizon) {
      this.playOne(this.nextDue);
      this.nextDue++;
    }
    this.playControls();
  }

  playControls() {
    const horizon = this.songTime + PLAY_HORIZON * this.tempo;
    while (this.nextControl < this.songControls.length && this.songControls[this.nextControl][0] <= horizon) {
      const c = this.songControls[this.nextControl];
      const delay = Math.max(0, (c[0] - this.songTime) / this.tempo);
      this.emit({ kind: 'control', instrument: controlCode(c[2]), channel: c[1], delay, detune: c[3] });
      this.nextControl++;
    }
  }

  scaledVelocity(vel) { return clamp(nlRound(vel * this.settings.volume / 127), 0, 127); }

  playOne(i) {
    const n = this.songNotes[i];
    const start = n[0];
    const dur = n[1];
    const vel = this.scaledVelocity(n[3]);
    const channel = n[5];
    // A note still in the future keeps its real length.
    const elapsed = this.songTime - start;
    let remain = dur;
    if (elapsed > 0) remain = dur - elapsed;
    if (remain <= 0.01 || vel <= 0) return;
    const delay = Math.max(0, (start - this.songTime) / this.tempo);
    const held = remain / this.tempo;
    const inst = this.pickedInstrument(n[4], channel, i);
    const [bend, wheel, level, soft] = this.noteExpr(i, start, channel);
    if (channel === 9 && inst === DRUM_KIT) {
      const v = Math.min(127, nlRound(vel * level * soft));
      if (v > 0) this.emit({ kind: 'play-drum-later', delay, drum: n[2], velocity: v });
    } else {
      const v = clamp(nlRound(vel * soft), 0, 127);
      const program = instrumentNumber(inst);
      this.emit({
        kind: 'play-note-expressive', delay, instrument: program == null ? 0 : program, note: n[2], velocity: v,
        duration: held, detune: Number.isFinite(bend) ? bend : 0, mod: clamp(Math.round(wheel), 0, 127),
        gain: clamp(level, 0, 4), channel,
      });
    }
  }

  noteExpr(i, start, channel) {
    if (start < this.songTime - 0.001) return expressionAt(this.song, this.songTime, channel);
    if (i >= 0 && i < this.songExpression.length) return this.songExpression[i];
    return [0, 0, 1, 1];
  }

  // picked-instrument: a track override wins, then the instrument menu, then the file.
  pickedInstrument(track, channel, index) {
    if (track >= 0 && track < this.trackOverrides.length && this.trackOverrides[track] !== FROM_FILE) return this.trackOverrides[track];
    if (this.settings.instrument !== FROM_FILE) return this.settings.instrument;
    if (channel === 9) return DRUM_KIT;
    if (index >= 0 && index < this.songPrograms.length) return this.songPrograms[index];
    return 'ACOUSTIC GRAND PIANO';
  }

  // track-voice: the instrument the tracks monitor names.
  trackVoice(track, channel, fileName) {
    if (track >= 0 && track < this.trackOverrides.length && this.trackOverrides[track] !== FROM_FILE) return this.trackOverrides[track];
    if (this.settings.instrument !== FROM_FILE) return this.settings.instrument;
    if (channel === 9) return DRUM_KIT;
    if (fileName) return fileName;
    return 'ACOUSTIC GRAND PIANO';
  }

  // choose-instrument
  chooseInstrument() {
    this.voiceGeneration++;
    if (this.settings.instrument !== FROM_FILE) this.preloadName(this.settings.instrument);
  }

  // apply-track-instrument
  setTrackInstrument(track, name) {
    if (track < 0 || track >= this.trackOverrides.length) return;
    this.trackOverrides[track] = name;
    this.voiceGeneration++;
    if (name !== FROM_FILE) this.preloadName(name);
  }

  // fill-track-chooser: one row per track with notes.
  trackChoices() {
    const rows = [];
    for (const t of this.songTracks) {
      if (t[1] <= 0) continue;
      let label = 'T' + t[0] + ' ' + t[2];
      for (const name of t[4]) label += '  [' + name + ']';
      rows.push({ track: t[0], label });
    }
    if (rows.length === 1) rows[0].label += ' (only track)';
    return rows;
  }

  // build-summary: one line per track that has notes.
  trackSummary() {
    const lines = [];
    for (const t of this.songTracks) {
      if (t[1] <= 0) continue;
      const id = t[0];
      const fileName = t[2];
      const channel = t[3];
      const used = this.trackVoice(id, channel, fileName);
      let bit = trackColorName(id) + '  T' + id + '  ' + used;
      if (used !== fileName) bit += ' (file: ' + fileName + ')';
      bit += '  ch ' + channel + '  ' + t[1] + ' notes';
      for (const name of t[4]) bit += '  [' + name + ']';
      lines.push({ track: id, color: trackColor(id), text: bit });
    }
    return lines;
  }

  summaryText() {
    const lines = this.trackSummary();
    if (lines.length) return lines.map((l) => l.text).join('\n');
    return this.songTracks.length ? '(no notes)' : '(no song)';
  }

  // time-y: 4.5 is the top of the keys; the look-ahead window ends on max-pycor.
  timeY(t) { return 4.5 + (t - this.songTime) / this.horizonSec * (WORLD.maxPycor - 4.5); }

  hasPedals() { return this.songPedals.length > 0; }

  pedalDownNow(kind) {
    for (const p of this.songPedals) if (p[2] === kind && p[0] <= this.songTime && this.songTime < p[1]) return true;
    return false;
  }

  // view is what refresh-roll, draw-bar, light-keys and draw-pedal-strip draw.
  view() {
    const t = this.songTime;
    const bars = [];
    const lit = new Map();
    const horizon = t + this.horizonSec;
    const top = WORLD.maxPycor + 0.49;
    for (let i = this.doneIndex; i < this.songNotes.length && this.songNotes[i][0] <= horizon; i++) {
      const n = this.songNotes[i];
      const ends = n[0] + n[1];
      if (ends < t - 0.05) continue;
      if (n[2] < 0 || n[2] > 127) continue;
      let y0 = this.timeY(n[0]);
      let y1 = this.timeY(ends);
      if (y0 < 4.5) y0 = 4.5;
      if (y0 > top) y0 = top;
      if (y1 > top) y1 = top;
      if (y1 < y0 + 0.15) y1 = y0 + 0.15;
      if (y1 > top) y1 = top;
      const color = trackColor(n[4]);
      bars.push({ x: n[2] - 21, y0, y1, color, track: n[4] });
      if (n[0] <= t && t < ends) lit.set(n[2] - 21, color);
    }
    const pedals = [];
    if (this.hasPedals()) {
      const cols = { sustain: SUSTAIN_COL, soft: SOFT_COL, sostenuto: SOST_COL };
      for (const p of this.songPedals) {
        if (p[1] >= t && p[0] <= horizon) {
          let y0 = this.timeY(p[0]);
          let y1 = this.timeY(p[1]);
          if (y0 < 5) y0 = 5;
          if (y1 > WORLD.maxPycor) y1 = WORLD.maxPycor;
          if (y1 >= y0) pedals.push({ x: cols[p[2]], y0: Math.floor(y0), y1: Math.floor(y1), kind: p[2] });
        }
      }
    }
    return {
      songTime: t, bars, lit, pedals, hasPedals: this.hasPedals(),
      down: { sustain: this.pedalDownNow('sustain'), soft: this.pedalDownNow('soft'), sostenuto: this.pedalDownNow('sostenuto') },
    };
  }
}

function controlCode(name) {
  if (name === 'mod') return 1;
  if (name === 'level') return 7;
  if (name === 'bend') return 128;
  return 0;
}

module.exports = {
  Player, WORLD, KEY_MAX, SUSTAIN_COL, SOFT_COL, SOST_COL, PLAY_HORIZON, DRUM_KIT, FROM_FILE,
  TRACK_COLORS, TRACK_COLOR_NAMES, NETLOGO_RGB, PEDAL_RGB, trackColor, trackColorName, blackKey, controlCode,
  GM_INSTRUMENTS,
};
