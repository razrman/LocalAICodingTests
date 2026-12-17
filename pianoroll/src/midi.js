'use strict';
// Standard MIDI File reader for Pianoroll. A JavaScript port of GoNetLogo's
// pkg/nl/ext/midi/smf.go and the midi extension reporters (midi.go,
// catalog.go) that PianorollV2 uses: notes, note-programs, note-expression,
// controls, pedals, tracks, and at.
//
// The parser accepts format 0 and format 1. It understands running status,
// tempo meta events, note on and note off (including note-on with velocity 0),
// program changes, pitch bend, and the channel controllers a piano roll needs:
// modulation (1), volume (7), expression (11), sustain (64), sostenuto (66),
// soft (67), and the pitch-bend range RPN (0). Time is seconds from the start
// of the file. Format 2 and SMPTE division are refused.
//
// Sustain and sostenuto change note durations. A key released while the
// damper is down lasts until the damper comes up. Sostenuto holds only the
// keys that were already down when it was pressed.

const { GM_INSTRUMENTS } = require('./instruments');

const KIND_TEMPO = 0;
const KIND_PROGRAM = 1;
const KIND_CONTROL = 2;
const KIND_BEND = 3;
const KIND_NOTE_OFF = 4;
const KIND_NOTE_ON = 5;

class MidiError extends Error {}

function u32(d, i) { return ((d[i] << 24) >>> 0) + (d[i + 1] << 16) + (d[i + 2] << 8) + d[i + 3]; }
function u16(d, i) { return (d[i] << 8) | d[i + 1]; }
function ascii(d, i, n) { let s = ''; for (let k = 0; k < n; k++) s += String.fromCharCode(d[i + k]); return s; }

// readVLQ returns [value, bytesRead].
function readVLQ(d, pos, end) {
  let n = 0;
  for (let i = 0; pos + i < end && i < 4; i++) {
    const b = d[pos + i];
    n = (n << 7) | (b & 0x7f);
    if ((b & 0x80) === 0) return [n, i + 1];
  }
  if (pos >= end) throw new MidiError('variable-length quantity is truncated');
  throw new MidiError('variable-length quantity is too long');
}

function toBytes(data) {
  if (data instanceof Uint8Array) return data;
  if (data instanceof ArrayBuffer) return new Uint8Array(data);
  if (ArrayBuffer.isView(data)) return new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
  throw new MidiError('midi: expected bytes');
}

// parse reads a format 0 or format 1 Standard MIDI File and returns a Song:
// { format, ppq, notes, tracks, channels, controls, pedals }.
function parse(input) {
  const d = toBytes(input);
  if (d.length < 14 || ascii(d, 0, 4) !== 'MThd') throw new MidiError('midi: not a Standard MIDI File');
  const hlen = u32(d, 4);
  if (hlen < 6 || 8 + hlen > d.length) throw new MidiError('midi: header is truncated');
  const format = u16(d, 8);
  const ntrks = u16(d, 10);
  const division = u16(d, 12);
  if (format !== 0 && format !== 1) throw new MidiError('midi: format ' + format + ' is not supported');
  if ((division & 0x8000) !== 0 || division === 0) throw new MidiError('midi: SMPTE time division is not supported');
  let pos = 8 + hlen;
  const events = [];
  let seq = 0;
  let maxTick = 0;
  for (let t = 0; t < ntrks; t++) {
    if (pos + 8 > d.length || ascii(d, pos, 4) !== 'MTrk') throw new MidiError('midi: track ' + t + ' is missing');
    const tlen = u32(d, pos + 4);
    pos += 8;
    if (pos + tlen > d.length) throw new MidiError('midi: track ' + t + ' is truncated');
    const end = pos + tlen;
    let tick = 0;
    let status = 0;
    trackLoop: while (pos < end) {
      const [delta, n] = readVLQ(d, pos, end);
      pos += n;
      tick += delta;
      if (tick > maxTick) maxTick = tick;
      if (pos >= end) throw new MidiError('midi: track ' + t + ' ended inside an event');
      const b = d[pos];
      if (b >= 0xf0) {
        status = 0;
        if (b === 0xff) {
          pos++;
          if (pos >= end) throw new MidiError('midi: track ' + t + ' meta event is truncated');
          const mtype = d[pos];
          pos++;
          const [ln, m] = readVLQ(d, pos, end);
          pos += m;
          if (pos + ln > end) throw new MidiError('midi: track ' + t + ' meta event is truncated');
          const p0 = pos;
          pos += ln;
          if (mtype === 0x2f) break trackLoop;
          if (mtype === 0x51 && ln === 3) {
            const us = (d[p0] << 16) | (d[p0 + 1] << 8) | d[p0 + 2];
            if (us > 0) events.push({ tick, track: t, seq: seq++, kind: KIND_TEMPO, ch: 0, a: us, b: 0 });
          }
          continue;
        }
        if (b === 0xf0 || b === 0xf7) {
          pos++;
          const [ln, m] = readVLQ(d, pos, end);
          pos += m;
          if (pos + ln > end) throw new MidiError('midi: track ' + t + ' sysex is truncated');
          pos += ln;
          continue;
        }
        throw new MidiError('midi: track ' + t + ' has system byte ' + b.toString(16).toUpperCase());
      }
      let st;
      if (b & 0x80) {
        st = b;
        status = b;
        pos++;
      } else {
        if (status < 0x80 || status >= 0xf0) throw new MidiError('midi: track ' + t + ' has running status with no previous status');
        st = status;
      }
      const hi = st & 0xf0;
      const need = hi === 0xc0 || hi === 0xd0 ? 1 : 2;
      if (pos + need > end) throw new MidiError('midi: track ' + t + ' event is truncated');
      const a = d[pos];
      const bb = need === 2 ? d[pos + 1] : 0;
      pos += need;
      const ch = st & 0x0f;
      switch (hi) {
        case 0x90:
          if (bb === 0) events.push({ tick, track: t, seq: seq++, kind: KIND_NOTE_OFF, ch, a, b: 0 });
          else events.push({ tick, track: t, seq: seq++, kind: KIND_NOTE_ON, ch, a, b: bb });
          break;
        case 0x80:
          events.push({ tick, track: t, seq: seq++, kind: KIND_NOTE_OFF, ch, a, b: 0 });
          break;
        case 0xb0:
          events.push({ tick, track: t, seq: seq++, kind: KIND_CONTROL, ch, a, b: bb });
          break;
        case 0xc0:
          events.push({ tick, track: t, seq: seq++, kind: KIND_PROGRAM, ch, a, b: 0 });
          break;
        case 0xe0:
          events.push({ tick, track: t, seq: seq++, kind: KIND_BEND, ch, a, b: bb });
          break;
        default:
          break;
      }
    }
    pos = end;
  }
  return buildSong(format, division, ntrks, maxTick, events);
}

function clamp7(n) { return n < 0 ? 0 : n > 127 ? 127 : n; }

function buildSong(format, ppq, ntrks, endTick, events) {
  events.sort((x, y) => (x.tick - y.tick) || (x.kind - y.kind) || (x.seq - y.seq));
  const tempos = [{ tick: 0, uspq: 500000 }];
  for (const e of events) {
    if (e.kind !== KIND_TEMPO) continue;
    const last = tempos[tempos.length - 1];
    if (last.tick === e.tick) { last.uspq = e.a; continue; }
    tempos.push({ tick: e.tick, uspq: e.a });
  }
  const secAt = (tick) => {
    let sec = 0;
    let prev = 0;
    let us = 500000;
    for (const p of tempos) {
      if (p.tick >= tick) break;
      if (p.tick > prev) {
        sec += (p.tick - prev) * us / ppq / 1e6;
        prev = p.tick;
      }
      us = p.uspq;
    }
    sec += (tick - prev) * us / ppq / 1e6;
    return sec;
  };

  const chs = [];
  for (let i = 0; i < 16; i++) {
    chs.push({
      program: 0, sustain: false, sostenuto: false, soft: false,
      cc7: 100, cc11: 127, mod: 0, bend: 8192, bendSemi: 2, bendCent: 0,
      rpnMSB: 127, rpnLSB: 127,
      on: new Map(), openPedal: new Map(),
      last: new Map([['bend', 0], ['mod', 0], ['level', 1]]),
    });
  }
  const notes = [];
  const controls = [];
  const pedals = [];
  const trackPedal = [];
  for (let i = 0; i < ntrks; i++) trackPedal.push(new Set());
  const markPedal = (track, kind) => { if (track >= 0 && track < trackPedal.length) trackPedal[track].add(kind); };
  const bendCents = (st) => (st.bend - 8192) / 8192 * (st.bendSemi * 100 + st.bendCent);
  const channelLevel = (st) => st.cc7 / 100 * st.cc11 / 127;
  const softFactor = (st) => (st.soft ? 0.72 : 1);
  const emit = (st, ch, track, kind, value, when) => {
    if (st.last.has(kind) && st.last.get(kind) === value) return;
    st.last.set(kind, value);
    controls.push({ time: when, channel: ch, track, kind, value });
  };
  const pedalDown = (st, ch, track, kind, down, when) => {
    markPedal(track, kind);
    const open = st.openPedal.get(kind);
    if (down && !open) {
      st.openPedal.set(kind, { start: when, end: 0, channel: ch, track, kind });
      return;
    }
    if (!down && open) {
      open.end = Math.max(when, open.start);
      pedals.push(open);
      st.openPedal.delete(kind);
    }
  };
  const endNote = (ch, pitch, when) => {
    const s = chs[ch].on.get(pitch);
    if (!s) return;
    const dur = when - s.start;
    if (dur > 0 && pitch >= 0 && pitch <= 127 && s.vel > 0) {
      notes.push({
        start: s.start, duration: dur, pitch, velocity: s.vel, track: s.track, channel: ch,
        program: s.program, bend: s.bend, mod: s.mod, level: s.level, soft: s.soft,
      });
    }
    chs[ch].on.delete(pitch);
  };

  for (const e of events) {
    if (e.kind === KIND_TEMPO) continue;
    const when = secAt(e.tick);
    const st = chs[e.ch];
    switch (e.kind) {
      case KIND_PROGRAM:
        if (e.a >= 0 && e.a <= 127) st.program = e.a;
        break;
      case KIND_BEND:
        st.bend = Math.min(16383, Math.max(0, e.a + e.b * 128));
        emit(st, e.ch, e.track, 'bend', bendCents(st), when);
        break;
      case KIND_CONTROL:
        switch (e.a) {
          case 1:
            st.mod = clamp7(e.b);
            emit(st, e.ch, e.track, 'mod', st.mod, when);
            break;
          case 7:
            st.cc7 = clamp7(e.b);
            emit(st, e.ch, e.track, 'level', channelLevel(st), when);
            break;
          case 11:
            st.cc11 = clamp7(e.b);
            emit(st, e.ch, e.track, 'level', channelLevel(st), when);
            break;
          case 64: {
            const down = e.b >= 64;
            pedalDown(st, e.ch, e.track, 'sustain', down, when);
            if (st.sustain && !down) {
              for (const [pitch, s] of [...st.on]) {
                if (s.sustainHold) {
                  s.sustainHold = false;
                  if (s.released && !s.sostenutoHold) endNote(e.ch, pitch, when);
                }
              }
            }
            st.sustain = down;
            break;
          }
          case 66: {
            const down = e.b >= 64;
            pedalDown(st, e.ch, e.track, 'sostenuto', down, when);
            if (!st.sostenuto && down) {
              for (const s of st.on.values()) if (!s.released) s.sostenutoHold = true;
            }
            if (st.sostenuto && !down) {
              for (const [pitch, s] of [...st.on]) {
                if (s.sostenutoHold) {
                  s.sostenutoHold = false;
                  if (s.released && !s.sustainHold) endNote(e.ch, pitch, when);
                }
              }
            }
            st.sostenuto = down;
            break;
          }
          case 67: {
            const down = e.b >= 64;
            pedalDown(st, e.ch, e.track, 'soft', down, when);
            st.soft = down;
            break;
          }
          case 100:
            st.rpnLSB = clamp7(e.b);
            break;
          case 101:
            st.rpnMSB = clamp7(e.b);
            break;
          case 6:
            if (st.rpnMSB === 0 && st.rpnLSB === 0) {
              st.bendSemi = clamp7(e.b);
              emit(st, e.ch, e.track, 'bend', bendCents(st), when);
            }
            break;
          case 38:
            if (st.rpnMSB === 0 && st.rpnLSB === 0) {
              st.bendCent = clamp7(e.b);
              emit(st, e.ch, e.track, 'bend', bendCents(st), when);
            }
            break;
          default:
            break;
        }
        break;
      case KIND_NOTE_OFF: {
        const s = st.on.get(e.a);
        if (!s) break;
        s.released = true;
        if (st.sustain) s.sustainHold = true;
        if (s.sustainHold || s.sostenutoHold) break;
        endNote(e.ch, e.a, when);
        break;
      }
      case KIND_NOTE_ON:
        if (st.on.has(e.a)) endNote(e.ch, e.a, when);
        st.on.set(e.a, {
          start: when, vel: e.b, track: e.track, program: st.program,
          bend: bendCents(st), mod: st.mod, level: channelLevel(st), soft: softFactor(st),
          released: false, sustainHold: false, sostenutoHold: false,
        });
        break;
      default:
        break;
    }
  }
  const endSec = secAt(endTick);
  for (let ch = 0; ch < 16; ch++) {
    for (const pitch of [...chs[ch].on.keys()]) endNote(ch, pitch, endSec);
    for (const open of chs[ch].openPedal.values()) {
      open.end = Math.max(endSec, open.start);
      pedals.push(open);
    }
  }
  // Stable sorts, the same keys as the Go code.
  notes.sort((x, y) => (x.start - y.start) || (x.track - y.track) || (x.channel - y.channel) || (x.pitch - y.pitch));
  pedals.sort((x, y) => (x.start - y.start) || (x.kind < y.kind ? -1 : x.kind > y.kind ? 1 : 0));

  const tracks = [];
  const trackProg = [];
  for (let i = 0; i < ntrks; i++) {
    tracks.push({ index: i, notes: 0, program: 0, channel: 0, drumKit: false, pedals: [] });
    trackProg.push(new Map());
  }
  const chProg = [];
  const chNotes = new Array(16).fill(0);
  for (let i = 0; i < 16; i++) chProg.push(new Map());
  for (const n of notes) {
    if (n.track >= 0 && n.track < ntrks) {
      tracks[n.track].notes++;
      const key = n.channel * 128 + n.program;
      trackProg[n.track].set(key, (trackProg[n.track].get(key) || 0) + 1);
    }
    chNotes[n.channel]++;
    chProg[n.channel].set(n.program, (chProg[n.channel].get(n.program) || 0) + 1);
  }
  for (let i = 0; i < ntrks; i++) {
    let bestN = 0;
    let bestCh = 0;
    let bestProg = 0;
    for (const [key, n] of trackProg[i]) {
      const ch = Math.floor(key / 128);
      const prog = key % 128;
      if (n > bestN || (n === bestN && (ch < bestCh || (ch === bestCh && prog < bestProg)))) {
        bestN = n; bestCh = ch; bestProg = prog;
      }
    }
    tracks[i].channel = bestCh;
    tracks[i].program = bestProg;
    tracks[i].drumKit = bestN > 0 && bestCh === 9;
    tracks[i].pedals = ['sustain', 'soft', 'sostenuto'].filter((k) => trackPedal[i].has(k));
  }
  const channels = [];
  for (let ch = 0; ch < 16; ch++) {
    if (chNotes[ch] === 0) continue;
    let bestN = 0;
    let bestProg = 0;
    for (const [prog, n] of chProg[ch]) {
      if (n > bestN || (n === bestN && prog < bestProg)) { bestN = n; bestProg = prog; }
    }
    channels.push({ index: ch, notes: chNotes[ch], program: bestProg, drumKit: ch === 9 });
  }
  return { format, ppq, notes, tracks, channels, controls, pedals };
}

// programName is the General MIDI name, or the drum kit on channel 9.
function programName(channel, program) {
  if (channel === 9) return 'STANDARD DRUM KIT';
  if (program < 0 || program >= GM_INSTRUMENTS.length) return GM_INSTRUMENTS[0];
  return GM_INSTRUMENTS[program];
}

function trackName(t) {
  if (t.notes === 0) return 'ACOUSTIC GRAND PIANO';
  if (t.drumKit) return 'STANDARD DRUM KIT';
  return programName(t.channel, t.program);
}

// expressionAt is [bend-cents, mod, level, soft] on channel ch at time t (midi:at).
function expressionAt(song, t, ch) {
  let bend = 0;
  let mod = 0;
  let level = 1;
  let soft = 1;
  if (!song) return [0, 0, 1, 1];
  ch = Math.max(0, Math.min(15, Math.trunc(ch)));
  for (const c of song.controls) {
    if (c.time > t) break;
    if (c.channel !== ch) continue;
    if (c.kind === 'bend') bend = c.value;
    else if (c.kind === 'mod') mod = Math.trunc(c.value);
    else if (c.kind === 'level') level = c.value;
  }
  for (const p of song.pedals) {
    if (p.channel === ch && p.kind === 'soft' && p.start <= t && t < p.end) soft = 0.72;
  }
  return [bend, mod, level, soft];
}

// The reporter shapes PianorollV2 reads, so the player logic can follow the model line by line.
const reporters = {
  notes: (s) => s.notes.map((n) => [n.start, n.duration, n.pitch, n.velocity, n.track, n.channel]),
  notePrograms: (s) => s.notes.map((n) => programName(n.channel, n.program)),
  noteExpression: (s) => s.notes.map((n) => [n.bend, n.mod, n.level, n.soft]),
  controls: (s) => s.controls.map((c) => [c.time, c.channel, c.kind, c.value]),
  pedals: (s) => s.pedals.map((p) => [p.start, p.end, p.kind, p.track, p.channel]),
  tracks: (s) => s.tracks.map((t) => [t.index, t.notes, trackName(t), t.channel, t.pedals.slice()]),
};

module.exports = { parse, programName, trackName, expressionAt, reporters, MidiError, readVLQ };
