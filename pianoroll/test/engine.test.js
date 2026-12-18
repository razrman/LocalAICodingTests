'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { parse } = require('../src/midi');
const { Player, PLAY_HORIZON, WORLD, LOW_KEY, HIGH_KEY, KEY_COUNT } = require('../src/engine');
const { smf } = require('./smf');

// One note every 0.25 s for 4 s on track 1 (violin), plus drum hits on track 2.
function song() {
  const mel = [[0, 0xc0, 40]];
  for (let i = 0; i < 16; i++) mel.push([i === 0 ? 0 : 0, 0x90, 60 + (i % 12), 100], [240, 0x80, 60 + (i % 12), 0]);
  const drums = [];
  for (let i = 0; i < 4; i++) drums.push([i === 0 ? 0 : 0, 0x99, 36, 100], [480, 0x89, 36, 0]);
  return parse(smf([[], mel, drums]));
}

function setup(settings) {
  let t = 100;
  const clock = { now: () => t, advance: (d) => { t += d; } };
  const p = new Player({ now: clock.now, settings });
  p.drain();
  p.load(song(), 'test.mid');
  return { p, clock, evs: p.drain() };
}

const kinds = (evs, k) => evs.filter((e) => e.kind === k);

test('loading stops music and preloads the song instruments and drums', () => {
  const { evs, p } = setup();
  assert.equal(evs[0].kind, 'stop-music');
  const pre = kinds(evs, 'preload');
  assert.ok(pre.some((e) => e.instrument === 40));
  assert.ok(pre.some((e) => e.drum === -1));
  assert.equal(p.noteCount, 20);
  assert.ok(Math.abs(p.songEnd - 4) < 1e-9);
});

test('play schedules the next 0.15 s on the audio clock with delays', () => {
  const { p } = setup();
  p.play();
  const evs = p.drain();
  const notes = kinds(evs, 'play-note-expressive');
  // only the start at 0 is inside the 0.15 s horizon
  assert.equal(notes.length, 1);
  assert.deepEqual(notes.map((n) => n.delay), [0]);
  assert.equal(notes[0].instrument, 40);
  assert.equal(notes[0].velocity, Math.floor(100 * 100 / 127 + 0.5));
  assert.ok(Math.abs(notes[0].duration - 0.25) < 1e-9);
  const drums = kinds(evs, 'play-drum-later');
  assert.equal(drums.length, 1); // only 0; 0.5 is past the horizon
  assert.equal(drums[0].drum, 36);
  assert.equal(PLAY_HORIZON, 0.15);
});

test('song time follows the clock; later steps schedule only new notes', () => {
  const { p, clock } = setup();
  p.play(); p.drain();
  clock.advance(0.3);
  const evs = p.step();
  assert.ok(Math.abs(p.songTime - 0.3) < 1e-9);
  const notes = kinds(evs, 'play-note-expressive');
  assert.equal(notes.length, 1); // 0.25 was beyond 0.15, now inside 0.3 + 0.15
  assert.ok(Math.abs(notes[0].delay - 0) < 1e-9); // 0.25 is already 0.05 s past
});

test('tempo scale doubles the horizon in song time and halves delays', () => {
  const { p } = setup({ tempoScale: 2 });
  p.play();
  const notes = kinds(p.drain(), 'play-note-expressive');
  assert.equal(notes.length, 2); // starts up to 2 * 0.15 s
  assert.ok(Math.abs(notes[1].delay - 0.125) < 1e-9); // 0.25 s of song at 2x tempo
  assert.ok(Math.abs(notes[0].duration - 0.125) < 1e-9);
});

test('changing volume or instrument silences and reschedules from the playhead', () => {
  const { p, clock } = setup();
  p.play(); p.drain();
  clock.advance(0.1);
  p.set('instrument', 'FLUTE');
  const pre = p.drain();
  assert.ok(pre.some((e) => e.kind === 'preload' && e.instrument === 73));
  const evs = p.step();
  assert.equal(evs[0].kind, 'stop-music');
  const notes = kinds(evs, 'play-note-expressive');
  assert.ok(notes.length >= 2);
  assert.ok(notes.every((n) => n.instrument === 73));
  // The note already sounding is re-sent with what is left of it.
  assert.ok(Math.abs(notes[0].duration - 0.15) < 1e-9);
});

test('a track override beats the instrument menu and the drum kit', () => {
  const { p } = setup({ instrument: 'TRUMPET' });
  p.setTrackInstrument(2, 'MARIMBA');
  p.play();
  const notes = kinds(p.drain(), 'play-note-expressive');
  assert.ok(notes.some((n) => n.instrument === 56)); // trumpet on track 1
  assert.ok(notes.some((n) => n.instrument === 12 && n.channel === 9)); // marimba replaces the drums
});

test('pause silences; play resumes from the same song time', () => {
  const { p, clock } = setup();
  p.play(); p.drain();
  clock.advance(1.1); p.step(); p.drain();
  p.pause();
  assert.deepEqual(p.drain().map((e) => e.kind), ['stop-music']);
  clock.advance(5);
  p.play();
  const evs = p.drain();
  assert.ok(Math.abs(p.songTime - 1.1) < 1e-9);
  const notes = kinds(evs, 'play-note-expressive');
  assert.ok(notes.length >= 1); // the note sounding at 1.1 s, re-sent from the playhead
  assert.ok(notes[0].delay === 0);
});

test('play stops at the end of the roll and the next play restarts', () => {
  const { p, clock } = setup();
  p.play(); p.drain();
  for (let i = 0; i < 50; i++) { clock.advance(0.1); p.step(); }
  assert.equal(p.running, false);
  assert.equal(p.atEnd, true);
  p.drain();
  p.play();
  assert.ok(p.songTime < 0.01);
  assert.ok(kinds(p.drain(), 'play-note-expressive').length === 1);
});

test('seek moves the playhead and replays from there', () => {
  const { p } = setup();
  p.seek(2.0);
  assert.equal(p.drain()[0].kind, 'stop-music');
  p.play();
  const notes = kinds(p.drain(), 'play-note-expressive');
  assert.ok(Math.abs(p.songTime - 2) < 1e-9);
  assert.equal(notes[0].note, 60 + (8 % 12));
});

test('reverb and vibrato changes are sent once', () => {
  const p = new Player({ now: () => 0 });
  const first = p.drain();
  assert.deepEqual(first.map((e) => e.kind), ['set-reverb', 'set-vibrato']);
  assert.equal(first[0].note, 1); assert.equal(first[0].velocity, 30);
  p.set('reverbLevel', 30);
  assert.equal(p.drain().length, 0);
  p.set('reverb', false);
  const ev = p.drain();
  assert.equal(ev.length, 1); assert.equal(ev[0].kind, 'set-reverb'); assert.equal(ev[0].note, 0);
});

test('the view places bars by time-y and lights sounding keys', () => {
  const { p, clock } = setup();
  p.play(); p.drain();
  clock.advance(0.1); p.step();
  const v = p.view();
  const first = v.bars.find((b) => b.x === 60 - 21);
  assert.ok(first);
  assert.equal(first.y0, 4.5); // already reached the keys
  assert.ok(v.lit.has(60 - 21));
  const at1 = v.bars.find((b) => b.x === 64 - 21);
  // start 1.0, horizon 5 s, rows 4.5..68
  assert.ok(Math.abs(at1.y0 - (4.5 + (1.0 - 0.1) / 5 * 63.5)) < 1e-9);
});

test('tracks monitor and track menu follow the model text', () => {
  const { p } = setup();
  assert.deepEqual(p.trackChoices().map((r) => r.label), ['T1 VIOLIN', 'T2 STANDARD DRUM KIT']);
  const lines = p.summaryText().split('\n');
  assert.equal(lines[0], 'orange  T1  VIOLIN  ch 0  16 notes');
  assert.equal(lines[1], 'yellow  T2  STANDARD DRUM KIT  ch 9  4 notes');
  p.setTrackInstrument(1, 'CELLO');
  assert.equal(p.summaryText().split('\n')[0], 'orange  T1  CELLO (file: VIOLIN)  ch 0  16 notes');
});

test('pedal state: view().pedals reports soft, sostenuto and sustain down at the playhead', () => {
  let t = 0;
  const p = new Player({ now: () => t });
  p.load(parse(smf([[
    [0, 0x90, 60, 100], [240, 0xb0, 64, 127], [0, 0x80, 60, 0],
    [240, 0xb0, 67, 127], [240, 0xb0, 66, 127], [240, 0xb0, 66, 0],
    [240, 0xb0, 64, 0], [240, 0xb0, 67, 0],
    [240, 0x90, 62, 100], [480, 0x80, 62, 0],
  ]])), 'pedal.mid');
  // sustain 0.25..1.25 s, soft 0.5..1.5 s, sostenuto 0.75..1.0 s
  const none = { soft: false, sostenuto: false, sustain: false };
  let v = p.view();
  assert.equal(v.hasPedals, true);
  assert.deepEqual(v.pedals, none);
  assert.equal(v.down, undefined); // the old right-side strip state is gone
  p.play();
  const at = (time) => { t = time; p.step(); return p.view().pedals; };
  assert.deepEqual(at(0.3), { soft: false, sostenuto: false, sustain: true });
  assert.deepEqual(at(0.6), { soft: true, sostenuto: false, sustain: true });
  assert.deepEqual(at(0.8), { soft: true, sostenuto: true, sustain: true });
  assert.deepEqual(at(1.1), { soft: true, sostenuto: false, sustain: true });
  assert.deepEqual(at(1.3), { soft: true, sostenuto: false, sustain: false });
  assert.deepEqual(at(1.6), none);
});

test('songs without pedals report every pedal up', () => {
  const { p } = setup();
  assert.equal(p.view().hasPedals, false);
  assert.deepEqual(p.view().pedals, { soft: false, sostenuto: false, sustain: false });
});

test('the view is a standard 88-key piano: MIDI 21 (A0) to 108 (C8)', () => {
  assert.equal(LOW_KEY, 21);
  assert.equal(HIGH_KEY, 108);
  assert.equal(KEY_COUNT, 88);
  assert.equal(WORLD.minPxcor, 0);
  assert.equal(WORLD.maxPxcor, 87);
  let t = 0;
  const p = new Player({ now: () => t });
  p.load(parse(smf([[
    [0, 0x90, 21, 100], [0, 0x90, 60, 100], [0, 0x90, 108, 100],
    [480, 0x80, 21, 0], [0, 0x80, 60, 0], [0, 0x80, 108, 0],
  ]])), 'keys.mid');
  p.play(); t = 0.1; p.step();
  const v = p.view();
  assert.deepEqual(v.bars.map((b) => b.x).sort((a, b) => a - b), [0, 39, 87]);
  assert.deepEqual([...v.lit.keys()].sort((a, b) => a - b), [0, 39, 87]);
  for (const b of v.bars) assert.ok(b.x >= 0 && b.x < KEY_COUNT);
});

test('notes outside MIDI 21..108 still play but are left off the 88-key roll', () => {
  let t = 0;
  const p = new Player({ now: () => t });
  p.load(parse(smf([[
    [0, 0x90, 12, 100], [0, 0x90, 20, 100], [0, 0x90, 64, 100], [0, 0x90, 109, 100], [0, 0x90, 120, 100],
    [480, 0x80, 12, 0], [0, 0x80, 20, 0], [0, 0x80, 64, 0], [0, 0x80, 109, 0], [0, 0x80, 120, 0],
  ]])), 'range.mid');
  p.drain();
  p.play();
  const played = kinds(p.drain(), 'play-note-expressive').map((e) => e.note).sort((a, b) => a - b);
  assert.deepEqual(played, [12, 20, 64, 109, 120]);
  t = 0.1; p.step();
  const v = p.view();
  assert.deepEqual(v.bars.map((b) => b.x), [64 - 21]);
  assert.deepEqual([...v.lit.keys()], [64 - 21]);
});
