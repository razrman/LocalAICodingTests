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
