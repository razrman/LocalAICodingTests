'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { parse, programName, expressionAt, reporters, MidiError } = require('../src/midi');
const { smf, tempo } = require('./smf');

const near = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) < eps, a + ' != ' + b);

test('format 0: notes in seconds at the default 120 bpm, sorted', () => {
  const song = parse(smf([[
    [0, 0x90, 60, 100], [480, 0x80, 60, 0], [0, 0x90, 64, 90], [240, 0x80, 64, 0],
  ]]));
  assert.equal(song.format, 0);
  assert.equal(song.notes.length, 2);
  near(song.notes[0].start, 0); near(song.notes[0].duration, 0.5);
  assert.equal(song.notes[0].pitch, 60); assert.equal(song.notes[0].velocity, 100);
  near(song.notes[1].start, 0.5); near(song.notes[1].duration, 0.25);
  assert.deepEqual(reporters.notes(song)[1], [0.5, 0.25, 64, 90, 0, 0]);
});

test('running status and note-on with velocity 0 as note-off', () => {
  const song = parse(smf([[[0, 0x90, 60, 100], [480, 60, 0], [0, 62, 80], [480, 62, 0]]]));
  assert.equal(song.notes.length, 2);
  near(song.notes[1].start, 0.5); near(song.notes[1].duration, 0.5);
});

test('tempo changes are applied from their tick on', () => {
  const song = parse(smf([[[0, ...tempo(1000000)], [0, 0x90, 60, 100], [480, 0x80, 60, 0], [0, ...tempo(250000)], [0, 0x90, 62, 100], [480, 0x80, 62, 0]]]));
  near(song.notes[0].duration, 1);
  near(song.notes[1].start, 1); near(song.notes[1].duration, 0.25);
});

test('format 1: tempo in the conductor track applies to every track; track info', () => {
  const song = parse(smf([
    [[0, ...tempo(600000)]],
    [[0, 0xc0, 40], [0, 0x90, 67, 100], [480, 0x80, 67, 0]],
    [[0, 0x99, 36, 110], [120, 0x89, 36, 0]],
  ]));
  assert.equal(song.format, 1);
  near(song.notes.find((n) => n.pitch === 67).duration, 0.6);
  const tr = reporters.tracks(song);
  assert.deepEqual(tr[0], [0, 0, 'ACOUSTIC GRAND PIANO', 0, []]);
  assert.deepEqual(tr[1], [1, 1, 'VIOLIN', 0, []]);
  assert.deepEqual(tr[2], [2, 1, 'STANDARD DRUM KIT', 9, []]);
  assert.deepEqual(reporters.notePrograms(song), ['VIOLIN', 'STANDARD DRUM KIT']);
});

test('sustain pedal holds released keys until the pedal lifts', () => {
  const song = parse(smf([[
    [0, 0xb0, 64, 127], [0, 0x90, 60, 100], [240, 0x80, 60, 0], [720, 0xb0, 64, 0],
  ]]));
  near(song.notes[0].duration, 1);
  assert.equal(song.pedals.length, 1);
  assert.deepEqual(reporters.pedals(song)[0], [0, 1, 'sustain', 0, 0]);
  assert.deepEqual(song.tracks[0].pedals, ['sustain']);
});

test('sostenuto holds only keys that were down when it was pressed', () => {
  const song = parse(smf([[
    [0, 0x90, 60, 100], [120, 0xb0, 66, 127], [0, 0x90, 64, 100], [120, 0x80, 60, 0], [0, 0x80, 64, 0], [720, 0xb0, 66, 0],
  ]]));
  const c = song.notes.find((n) => n.pitch === 60);
  const e = song.notes.find((n) => n.pitch === 64);
  near(c.duration, 1); // held until sostenuto lifts at 1.0 s
  near(e.duration, 0.125); // pressed after sostenuto: not held
});

test('soft pedal scales the note and shows in midi:at; controls are deduplicated', () => {
  const song = parse(smf([[
    [0, 0xb0, 67, 127], [0, 0x90, 60, 100], [480, 0x80, 60, 0], [0, 0xb0, 67, 0],
    [0, 0xb0, 7, 100], [0, 0xb0, 7, 50], [0, 0xb0, 1, 64], [0, 0x90, 62, 100], [480, 0x80, 62, 0],
  ]]));
  near(song.notes[0].soft, 0.72);
  near(song.notes[1].soft, 1);
  near(song.notes[1].level, 50 / 100);
  assert.equal(song.notes[1].mod, 64);
  // CC7 100 equals the default level and is not repeated.
  assert.deepEqual(reporters.controls(song).map((c) => c[2]), ['level', 'mod']);
  assert.deepEqual(expressionAt(song, 0.25, 0), [0, 0, 1, 0.72]);
  const late = expressionAt(song, 0.75, 0);
  near(late[2], 0.5); assert.equal(late[1], 64); assert.equal(late[3], 1);
});

test('pitch bend in cents follows the RPN 0 bend range', () => {
  const song = parse(smf([[
    [0, 0xb0, 101, 0], [0, 0xb0, 100, 0], [0, 0xb0, 6, 12], [0, 0xe0, 0, 96], [0, 0x90, 60, 100], [480, 0x80, 60, 0],
  ]]));
  // 96*128 = 12288 => (12288-8192)/8192 * 1200 = 600 cents
  near(song.notes[0].bend, 600);
});

test('a repeated note-on ends the earlier note; open notes end at the end of the file', () => {
  const song = parse(smf([[[0, 0x90, 60, 100], [240, 0x90, 60, 100], [480, 0xff, 0x01, 1, 65]]]));
  assert.equal(song.notes.length, 2);
  near(song.notes[0].duration, 0.25);
  near(song.notes[1].duration, 0.5);
});

test('refuses format 2, SMPTE, junk and truncated files', () => {
  const f2 = smf([[[0, 0x90, 60, 1]]]); f2[9] = 2;
  assert.throws(() => parse(f2), /format 2/);
  const smpte = smf([[[0, 0x90, 60, 1]]]); smpte[12] = 0xe7; smpte[13] = 40;
  assert.throws(() => parse(smpte), /SMPTE/);
  assert.throws(() => parse(new Uint8Array([1, 2, 3])), MidiError);
  const t = smf([[[0, 0x90, 60, 100], [480, 0x80, 60, 0]]]);
  assert.throws(() => parse(t.slice(0, t.length - 6)), /truncated|ended inside/);
});

test('program names: channel 9 is the drum kit', () => {
  assert.equal(programName(9, 0), 'STANDARD DRUM KIT');
  assert.equal(programName(0, 0), 'ACOUSTIC GRAND PIANO');
  assert.equal(programName(0, 127), 'GUNSHOT');
  assert.equal(programName(0, 999), 'ACOUSTIC GRAND PIANO');
});

test('every song in the bundled library parses and has notes', () => {
  const root = path.join(__dirname, '..', 'assets', 'midi');
  const groups = JSON.parse(fs.readFileSync(path.join(root, 'manifest.json'), 'utf8')).groups;
  let count = 0;
  for (const g of groups) {
    const files = JSON.parse(fs.readFileSync(path.join(root, g.slug, 'manifest.json'), 'utf8')).files;
    assert.ok(files.length > 0, g.slug + ' is empty');
    for (const f of files) {
      const song = parse(fs.readFileSync(path.join(root, g.slug, f)));
      assert.ok(song.notes.length > 0, f + ' has no notes');
      count++;
    }
  }
  assert.ok(count >= 290, 'only ' + count + ' songs');
});
