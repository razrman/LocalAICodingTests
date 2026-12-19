'use strict';
// MP3 / MP4 recording helpers: file names, even sizes, frame timing, ffmpeg
// arguments, and the Record button state machine.
const test = require('node:test');
const assert = require('node:assert/strict');
const R = require('../src/recording');

test('default file names come from the song name and the chosen format', () => {
  assert.equal(R.defaultFileName('Maple Leaf Rag.mid', 'video'), 'Maple Leaf Rag.mp4');
  assert.equal(R.defaultFileName('Maple Leaf Rag.midi', 'audio'), 'Maple Leaf Rag.mp3');
  assert.equal(R.extensionFor('audio'), 'mp3');
  assert.equal(R.extensionFor('video'), 'mp4');
});

test('file names drop characters that are not allowed in file names', () => {
  assert.equal(R.safeFileStem('a/b\\c:d*e?f"g<h>i|j.mid'), 'a b c d e f g h i j');
  assert.equal(R.safeFileStem('   '), 'Pianoroll recording');
  assert.equal(R.safeFileStem('...'), 'Pianoroll recording');
  assert.equal(R.safeFileStem(null), 'Pianoroll recording');
  assert.ok(R.safeFileStem('x'.repeat(300)).length <= 120);
});

test('video sizes are rounded down to even numbers for H.264', () => {
  assert.deepEqual(R.evenSize(1321, 859), { width: 1320, height: 858 });
  assert.deepEqual(R.evenSize(1320, 860), { width: 1320, height: 860 });
  assert.deepEqual(R.evenSize(1, 0), { width: 2, height: 2 });
  const s = R.evenSize(2641.7, 1719.2);
  assert.equal(s.width % 2, 0);
  assert.equal(s.height % 2, 0);
});

test('the frame list gives each frame the time until the next, and the last runs to the end', () => {
  const text = R.concatList([{ file: 'f0.jpg', t: 0.02 }, { file: 'f1.jpg', t: 0.5 }, { file: 'f2.jpg', t: 1.0 }], 1.4);
  const lines = text.trim().split('\n');
  assert.equal(lines[0], 'ffconcat version 1.0');
  assert.deepEqual(lines.slice(1), [
    "file 'f0.jpg'", 'duration 0.500000',
    "file 'f1.jpg'", 'duration 0.500000',
    "file 'f2.jpg'", 'duration 0.400000',
    "file 'f2.jpg'",
  ]);
});

test('video ffmpeg arguments make H.264/AAC MP4 with faststart and even size', () => {
  const a = R.ffmpegArgs({ mode: 'video', audioFile: 'a.webm', concatFile: 'f.ffconcat', outFile: 'o.mp4', size: { width: 1321, height: 859 } });
  assert.ok(a.includes('libx264'));
  assert.ok(a.includes('aac'));
  assert.ok(a.includes('+faststart'));
  assert.ok(a.some((x) => x.startsWith('scale=1320:858')));
  assert.equal(a[a.length - 1], 'o.mp4');
});

test('audio ffmpeg arguments make an MP3 with libmp3lame', () => {
  const a = R.ffmpegArgs({ mode: 'audio', audioFile: 'a.webm', outFile: 'o.mp3' });
  assert.ok(a.includes('libmp3lame'));
  assert.ok(a.includes('-vn'));
  assert.ok(!a.includes('libx264'));
  assert.equal(a[a.length - 1], 'o.mp3');
});

test('Record arms and disarms, and Play starts recording only when armed', () => {
  const s = R.createRecordState();
  assert.equal(s.mode, 'video');
  assert.equal(s.armed, false);
  assert.equal(s.playbackStarted(), null);
  assert.equal(s.clickRecord(), 'armed');
  assert.equal(s.clickRecord(), 'disarmed');
  assert.equal(s.playbackStarted(), null);
  s.clickRecord();
  assert.equal(s.playbackStarted(), 'start');
  assert.equal(s.phase, 'recording');
  assert.equal(s.recordedMode, 'video');
});

test('pause and resume keep the same recording; the end finalizes it', () => {
  const s = R.createRecordState();
  s.clickRecord();
  s.playbackStarted();
  assert.equal(s.playbackPaused(), 'pause');
  assert.equal(s.phase, 'paused');
  assert.equal(s.clickRecord(), null, 'cannot disarm while recording');
  assert.equal(s.setMode('audio'), false, 'cannot switch format while recording');
  assert.equal(s.playbackStarted(), 'resume');
  assert.equal(s.phase, 'recording');
  assert.equal(s.playbackEnded(12), 'finalize');
  assert.equal(s.phase, 'finalizing');
  assert.equal(s.setMode('audio'), false, 'cannot switch format while finalizing');
  s.finalized(true);
  assert.equal(s.phase, 'ready');
  assert.equal(s.recordedMode, 'video');
});

test('stopping early discards recordings shorter than 0.2 s', () => {
  const s = R.createRecordState('audio');
  s.clickRecord();
  s.playbackStarted();
  assert.equal(s.recordedMode, 'audio');
  assert.equal(s.playbackEnded(0.1), 'discard');
  assert.equal(s.phase, 'idle');
  s.playbackStarted();
  assert.equal(s.playbackPaused(), 'pause');
  assert.equal(s.playbackEnded(0.5), 'finalize', 'Stop while paused still finalizes');
});

test('a new playback while armed starts a new take; loading a song clears a finished one', () => {
  const s = R.createRecordState();
  s.clickRecord();
  s.playbackStarted();
  s.playbackEnded(5);
  s.finalized(true);
  assert.equal(s.playbackStarted(), 'start');
  s.playbackEnded(5);
  s.finalized(true);
  assert.equal(s.songChanged(), 'clear');
  assert.equal(s.phase, 'idle');
  s.clickRecord(); // disarm
  s.clickRecord(); // arm
  s.playbackStarted();
  s.playbackEnded(5);
  s.finalized(true);
  s.clickRecord(); // disarm
  assert.equal(s.playbackStarted(), 'clear', 'replaying without recording clears the old download');
});

test('the format switch changes mode when not recording', () => {
  const s = R.createRecordState();
  assert.equal(s.setMode('audio'), true);
  assert.equal(s.mode, 'audio');
  assert.equal(s.setMode('other'), false);
  assert.equal(s.setMode('video'), true);
});
