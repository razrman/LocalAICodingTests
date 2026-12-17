'use strict';
// Downloads the FluidR3 General MIDI sample banks (about 15 MB, MIT license)
// into assets/soundfont/v1 so the app plays recorded instruments offline.
// They are the same files GoNetLogo serves; they are not committed to git.
//
//   node scripts/fetch-soundfont.js             download what is missing
//   node scripts/fetch-soundfont.js --optional  warn instead of failing (npm start)
//   PIANOROLL_SOUNDFONT_SRC=/dir node scripts/fetch-soundfont.js   copy from a local folder
//
// Without the banks the app still plays, on the built-in oscillator synth.
const fs = require('fs');
const path = require('path');

const BASE = process.env.PIANOROLL_SOUNDFONT_URL || 'https://app.sapienexmachina.si/assets/soundfont/v1/';
const dest = path.join(__dirname, '..', 'assets', 'soundfont', 'v1');
const optional = process.argv.includes('--optional');

async function get(name) {
  const src = process.env.PIANOROLL_SOUNDFONT_SRC;
  if (src) return fs.readFileSync(path.join(src, name));
  const res = await fetch(BASE + name);
  if (!res.ok) throw new Error(name + ': HTTP ' + res.status);
  return Buffer.from(await res.arrayBuffer());
}

function complete(manifest) {
  if (!fs.existsSync(path.join(dest, 'NOTICE'))) return false;
  return manifest.files.every((f) => {
    const p = path.join(dest, f.file);
    return fs.existsSync(p) && fs.statSync(p).size === f.bytes;
  });
}

async function main() {
  fs.mkdirSync(dest, { recursive: true });
  const local = path.join(dest, 'manifest.json');
  if (fs.existsSync(local)) {
    const m = JSON.parse(fs.readFileSync(local, 'utf8'));
    if (complete(m)) {
      console.log('soundfont: ' + m.files.length + ' banks already in assets/soundfont/v1');
      return;
    }
  }
  const manifest = JSON.parse((await get('manifest.json')).toString('utf8'));
  const todo = manifest.files.filter((f) => {
    const p = path.join(dest, f.file);
    return !(fs.existsSync(p) && fs.statSync(p).size === f.bytes);
  });
  let done = 0;
  const queue = todo.slice();
  async function worker() {
    while (queue.length) {
      const f = queue.shift();
      const buf = await get(f.file);
      if (buf.length !== f.bytes) throw new Error(f.file + ': expected ' + f.bytes + ' bytes, got ' + buf.length);
      fs.writeFileSync(path.join(dest, f.file), buf);
      done++;
    }
  }
  await Promise.all(Array.from({ length: 8 }, worker));
  fs.writeFileSync(path.join(dest, 'NOTICE'), await get('NOTICE'));
  fs.writeFileSync(local, JSON.stringify(manifest, null, 2));
  console.log('soundfont: downloaded ' + done + ' banks, ' + (manifest.totalBytes / 1e6).toFixed(1) + ' MB total');
}

main().catch((e) => {
  if (optional) {
    console.warn('soundfont: not downloaded (' + e.message + '); the app will use its oscillator synth');
    return;
  }
  console.error('soundfont: ' + e.message);
  process.exit(1);
});
