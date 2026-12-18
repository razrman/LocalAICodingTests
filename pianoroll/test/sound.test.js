'use strict';
// The sound events from the player, played through GoNetLogo's SoundPlayer
// (src/vendor/sound.ts) with a fake output, so the two halves are checked together.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('path');
const os = require('os');
const fs = require('fs');
const esbuild = require('esbuild');

const out = path.join(os.tmpdir(), 'pianoroll-sound-' + process.pid + '.cjs');
esbuild.buildSync({
  entryPoints: [path.join(__dirname, '..', 'src', 'vendor', 'sound.ts')],
  outfile: out, bundle: true, format: 'cjs', platform: 'node', logLevel: 'silent',
  define: { 'import.meta.env': JSON.stringify({ VITE_SOUNDFONT_BASE: 'app://pianoroll/assets/soundfont/v1/' }) },
});
const { SoundPlayer } = require(out);
fs.unlinkSync(out);
const { parse } = require('../src/midi');
const { Player } = require('../src/engine');
const { smf } = require('./smf');

function fakeOutput() {
  const calls = { notes: [], drums: [], stopped: 0, reverb: [], vibrato: [], controls: [] };
  const stopFn = () => { const f = () => { calls.stopped++; }; f.control = (cc, v, w) => calls.controls.push([cc, v, w]); return f; };
  return {
    calls,
    startNote(instrument, note, velocity, sched) { calls.notes.push({ instrument, note, velocity, sched }); return stopFn(); },
    playDrum(drum, velocity, when, gain) { calls.drums.push({ drum, velocity, when, gain }); return stopFn(); },
    setReverb(on, level) { calls.reverb.push([on, level]); },
    setVibrato(on, depth) { calls.vibrato.push([on, depth]); },
  };
}

test('player events drive SoundPlayer on the audio clock', () => {
  const out = fakeOutput();
  let audioNow = 10;
  const sp = new SoundPlayer(out, () => audioNow);
  let t = 0;
  const p = new Player({ now: () => t });
  sp.handle(p.drain());
  assert.deepEqual(out.calls.reverb, [[true, 30]]);
  assert.deepEqual(out.calls.vibrato, [[true, 50]]);
  const song = parse(smf([[
    [0, 0xe0, 0, 80], [0, 0x90, 60, 100], [240, 0x80, 60, 0], [0, 0x90, 62, 100], [240, 0x80, 62, 0],
    [0, 0x99, 38, 120], [240, 0x89, 38, 0],
  ]]));
  p.load(song, 'x.mid');
  p.play();
  sp.handle(p.drain());
  // The second note (0.25 s) is past the 0.15 s horizon, so it is scheduled by a later step.
  t = 0.1; audioNow = 10.1;
  sp.handle(p.step());
  t = 0.4; audioNow = 10.4;
  sp.handle(p.step());
  assert.equal(out.calls.notes.length, 2);
  const [a, b] = out.calls.notes;
  assert.equal(a.sched.when, 10);
  assert.ok(Math.abs(b.sched.when - 10.25) < 1e-9);
  assert.ok(Math.abs(a.sched.until - 10.25) < 1e-9);
  // 80*128 = 10240 => +500 cents? (10240-8192)/8192*200 = 50 cents
  assert.ok(Math.abs(a.sched.detune - 50) < 1e-9);
  assert.equal(out.calls.drums.length, 1);
  assert.ok(Math.abs(out.calls.drums[0].when - 10.5) < 1e-9);
  p.pause();
  sp.handle(p.drain());
  assert.ok(out.calls.stopped >= 3);
});

function strictAudioContext(initialTime = 0) {
  let currentTime = initialTime;
  const created = { oscs: [], gains: [], buffers: [] };
  function makeParam(initial = 0) {
    return {
      value: initial,
      events: [],
      setValueAtTime(v, t) { this.events.push(['set', v, t]); },
      linearRampToValueAtTime(v, t) { this.events.push(['lin', v, t]); },
      exponentialRampToValueAtTime() {},
      setTargetAtTime() {},
      cancelScheduledValues() {},
      cancelAndHoldAtTime() {},
    };
  }
  function makeNode(kind) {
    return {
      kind,
      connected: 0,
      disconnected: 0,
      connect() { this.connected++; return arguments[0]; },
      disconnect() { this.disconnected++; },
    };
  }
  function makeSource(kind) {
    const listeners = [];
    const s = Object.assign(makeNode(kind), {
      type: 'sine',
      buffer: null,
      loop: false,
      loopStart: 0,
      loopEnd: 0,
      frequency: makeParam(440),
      playbackRate: makeParam(1),
      detune: makeParam(0),
      started: false,
      startTime: null,
      stopTime: null,
      stopCalls: [],
      stopBeforeStartError: false,
      onended: null,
      addEventListener(ev, fn) { if (ev === 'ended') listeners.push(fn); },
      start(t = 0) {
        if (s.started) throw new Error('InvalidStateError: cannot call start more than once');
        s.started = true;
        s.startTime = t;
      },
      stop(t = 0) {
        if (!s.started) {
          s.stopBeforeStartError = true;
          throw new Error('InvalidStateError: cannot call stop without calling start first');
        }
        s.stopTime = t;
        s.stopCalls.push(t);
      },
      emitEnded() {
        for (const fn of listeners.splice(0)) fn();
        if (typeof s.onended === 'function') s.onended();
      },
    });
    return s;
  }
  return {
    get currentTime() { return currentTime; },
    set currentTime(t) { currentTime = t; },
    sampleRate: 44100,
    state: 'running',
    destination: makeNode('destination'),
    resume() { return Promise.resolve(); },
    createGain() {
      const g = Object.assign(makeNode('gain'), { gain: makeParam(1) });
      created.gains.push(g);
      return g;
    },
    createConvolver() { return Object.assign(makeNode('convolver'), { buffer: null }); },
    createBuffer(channels, length, rate) {
      const data = Array.from({ length: channels }, () => new Float32Array(length));
      return { duration: length / rate, getChannelData(i) { return data[i]; } };
    },
    createOscillator() { const o = makeSource('osc'); created.oscs.push(o); return o; },
    createBufferSource() { const s = makeSource('bufsrc'); created.buffers.push(s); return s; },
    created,
  };
}

function loadSoundModule() {
  const file = path.join(os.tmpdir(), 'pianoroll-sound-ctx-' + process.pid + '-' + Math.random().toString(36).slice(2) + '.cjs');
  esbuild.buildSync({
    entryPoints: [path.join(__dirname, '..', 'src', 'vendor', 'sound.ts')],
    outfile: file, bundle: true, format: 'cjs', platform: 'node', logLevel: 'silent',
    define: { 'import.meta.env': JSON.stringify({ VITE_SOUNDFONT_BASE: 'app://pianoroll/assets/soundfont/v1/' }) },
  });
  const mod = require(file);
  fs.unlinkSync(file);
  return mod;
}

test('outputForContext starts sources before scheduling stop and disconnects nodes on ended', () => {
  const { outputForContext } = loadSoundModule();
  const ctx = strictAudioContext(10);
  const audioOut = outputForContext(ctx);
  // Violin (program 40) gets a default vibrato LFO plus the main oscillator.
  audioOut.startNote(40, 60, 100, { when: 10, until: 10.5 });
  assert.equal(ctx.created.oscs.length, 2);
  for (const osc of ctx.created.oscs) {
    assert.equal(osc.started, true, 'osc must be started');
    assert.equal(osc.stopBeforeStartError, false, 'stop() must never be called before start()');
    assert.ok(osc.stopTime != null && osc.stopTime > 10.5, 'stop() must be scheduled after release');
  }
  // env (0), expr (1) and cut (2) are created before the master bus gains (3, 4, 5), then vib depth (6).
  const voiceGains = [ctx.created.gains[0], ctx.created.gains[1], ctx.created.gains[2], ctx.created.gains[6]];
  ctx.created.oscs[0].emitEnded();
  assert.ok(ctx.created.oscs[0].disconnected > 0, 'source must disconnect on ended');
  for (const g of voiceGains) assert.ok(g.disconnected > 0, 'voice gain node must disconnect on ended');
  assert.ok(ctx.created.oscs[1].disconnected > 0, 'vibrato LFO must disconnect on ended');

  // Cancelling a scheduled future note before it starts must stop it and disconnect immediately.
  const beforeOscs = ctx.created.oscs.length;
  const beforeGains = ctx.created.gains.length;
  const stopFuture = audioOut.startNote(0, 64, 90, { when: 10.6, until: 11.0 });
  const futureOsc = ctx.created.oscs[beforeOscs];
  const futureGains = ctx.created.gains.slice(beforeGains);
  stopFuture();
  assert.equal(futureOsc.stopTime, 10, 'cancelled future note must be stopped immediately');
  assert.ok(futureOsc.disconnected > 0, 'cancelled future source must disconnect');
  for (const g of futureGains) assert.ok(g.disconnected > 0, 'cancelled future gain must disconnect');
});

test('SoundPlayer prunes expired note slots so controls do not accumulate over long playback', () => {
  const out = fakeOutput();
  let audioNow = 0;
  const sp = new SoundPlayer(out, () => audioNow);
  for (let i = 0; i < 80; i++) {
    audioNow = i * 0.5;
    sp.handle([{ kind: 'play-note-expressive', instrument: 0, note: 60 + (i % 12), velocity: 90, duration: 0.3, delay: 0, drum: 0, channel: 0 }]);
  }
  out.calls.controls.length = 0;
  audioNow = 40;
  sp.handle([{ kind: 'control', instrument: 7, note: 0, velocity: 0, duration: 0, drum: 0, channel: 0, delay: 0, detune: 0.8 }]);
  assert.ok(out.calls.controls.length < 20, 'expected pruned slots (<20), got ' + out.calls.controls.length);
  assert.ok(out.calls.controls.length > 0, 'recent active slots should still receive controls');
});

// Real SoundPlayer driving the real WebAudio output through the strict mock.
function loadFullSoundModule() {
  const file = path.join(os.tmpdir(), 'pianoroll-sound-full-' + process.pid + '-' + Math.random().toString(36).slice(2) + '.cjs');
  esbuild.buildSync({
    entryPoints: [path.join(__dirname, '..', 'src', 'vendor', 'sound.ts')],
    outfile: file, bundle: true, format: 'cjs', platform: 'node', logLevel: 'silent',
    define: { 'import.meta.env': JSON.stringify({ VITE_SOUNDFONT_BASE: 'app://pianoroll/assets/soundfont/v1/' }) },
  });
  const mod = require(file);
  fs.unlinkSync(file);
  return mod;
}

test('a repeated pitch inside the lookahead trims the earlier note at the repeat, not before it starts', () => {
  const { SoundPlayer: SP, outputForContext } = loadFullSoundModule();
  const ctx = strictAudioContext(10);
  const sp = new SP(outputForContext(ctx), () => ctx.currentTime);
  // Note 1: starts at now + 0.1, ends at now + 0.5. Note 2: same pitch, now + 0.3 to now + 0.7.
  sp.handle([{ kind: 'play-note-expressive', instrument: 0, note: 60, velocity: 100, duration: 0.4, delay: 0.1, drum: 0, channel: 0 }]);
  const first = ctx.created.oscs[0];
  const stopsAfterFirst = first.stopCalls ? first.stopCalls.length : 0;
  sp.handle([{ kind: 'play-note-expressive', instrument: 0, note: 60, velocity: 100, duration: 0.4, delay: 0.3, drum: 0, channel: 0 }]);
  const second = ctx.created.oscs[1];
  assert.equal(ctx.created.oscs.length, 2);
  assert.ok(Math.abs(first.startTime - 10.1) < 1e-9, 'note 1 starts at now + 0.1');
  assert.ok(Math.abs(second.startTime - 10.3) < 1e-9, 'note 2 starts at now + 0.3');
  // Note 1 must not be stopped at "now", and must end shortly after the repeat at 10.3.
  for (const t of first.stopCalls) {
    assert.ok(t > 10.1, 'note 1 is not stopped before it starts, got stop at ' + t);
  }
  const lastStop = Math.min(...first.stopCalls);
  assert.ok(lastStop >= 10.3 && lastStop <= 10.3 + 0.05, 'note 1 is trimmed at about 10.3, got ' + lastStop);
  assert.ok(first.stopCalls.length > stopsAfterFirst, 'note 1 gets a cut');
  // The cut fades a dedicated cut gain from 1 to 0 starting at 10.3.
  const cutGain = ctx.created.gains.find((g) => g.gain.events.some((e) => e[0] === 'lin' && e[1] === 0 && Math.abs(e[2] - 10.31) < 1e-6));
  assert.ok(cutGain, 'a cut gain ramps to 0 just after 10.3');
  assert.ok(cutGain.gain.events.some((e) => e[0] === 'set' && e[1] === 1 && Math.abs(e[2] - 10.3) < 1e-9), 'cut gain holds 1 until 10.3');
  // Note 2 plays its full length.
  for (const t of second.stopCalls) assert.ok(t > 10.7, 'note 2 is not cut, got ' + t);
  // Both clean up on ended, with no stop errors.
  first.emitEnded();
  second.emitEnded();
  assert.ok(first.disconnected > 0 && second.disconnected > 0, 'both sources disconnect on ended');
  assert.ok(cutGain.disconnected > 0, 'cut gain disconnects on ended');
  assert.equal(first.stopBeforeStartError || second.stopBeforeStartError, false);
  void stopsAfterFirst;
});

test('the same pitch starting at the same instant on two tracks is not cancelled', () => {
  const { SoundPlayer: SP, outputForContext } = loadFullSoundModule();
  const ctx = strictAudioContext(10);
  const sp = new SP(outputForContext(ctx), () => ctx.currentTime);
  sp.handle([
    { kind: 'play-note-expressive', instrument: 0, note: 64, velocity: 100, duration: 0.4, delay: 0.2, drum: 0, channel: 0 },
    { kind: 'play-note-expressive', instrument: 0, note: 64, velocity: 100, duration: 0.4, delay: 0.2, drum: 0, channel: 1 },
  ]);
  assert.equal(ctx.created.oscs.length, 2);
  for (const o of ctx.created.oscs) for (const t of o.stopCalls) assert.ok(t > 10.6, 'simultaneous unison is not cut, got ' + t);
});
