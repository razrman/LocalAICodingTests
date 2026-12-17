'use strict';
// Builds Standard MIDI Files in memory for the tests.
function vlq(n) {
  const out = [n & 0x7f];
  n >>= 7;
  while (n > 0) { out.unshift((n & 0x7f) | 0x80); n >>= 7; }
  return out;
}
// track(events): events are [deltaTicks, ...bytes].
function track(events) {
  const body = [];
  for (const [dt, ...bytes] of events) body.push(...vlq(dt), ...bytes);
  body.push(0, 0xff, 0x2f, 0);
  const len = body.length;
  return [0x4d, 0x54, 0x72, 0x6b, (len >>> 24) & 255, (len >>> 16) & 255, (len >>> 8) & 255, len & 255, ...body];
}
function smf(tracks, { format = tracks.length > 1 ? 1 : 0, ppq = 480 } = {}) {
  const head = [0x4d, 0x54, 0x68, 0x64, 0, 0, 0, 6, 0, format, 0, tracks.length, (ppq >> 8) & 255, ppq & 255];
  const out = head.slice();
  for (const t of tracks) out.push(...track(t));
  return Uint8Array.from(out);
}
const tempo = (us) => [0xff, 0x51, 3, (us >> 16) & 255, (us >> 8) & 255, us & 255];
module.exports = { smf, vlq, tempo };
