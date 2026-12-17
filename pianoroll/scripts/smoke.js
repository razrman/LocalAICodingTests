'use strict';
// Launches the app (or a built .app with --app <path>), lets it load the
// first library song and play three seconds, and checks what it reports.
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const root = path.join(__dirname, '..');
const i = process.argv.indexOf('--app');
const appPath = i > 0 ? process.argv[i + 1] : null;
const out = path.join(os.tmpdir(), 'pianoroll-smoke-' + process.pid + '.json');
let cmd;
let args;
if (appPath) {
  cmd = path.join(appPath, 'Contents', 'MacOS', path.basename(appPath, '.app'));
  args = [];
} else {
  cmd = require('electron');
  args = [root];
}
const child = spawn(cmd, args, { env: Object.assign({}, process.env, { PIANOROLL_SMOKE: out }), stdio: 'inherit' });
const timer = setTimeout(() => { console.error('smoke: timed out'); child.kill(); process.exit(1); }, 45000);
child.on('exit', () => {
  clearTimeout(timer);
  if (!fs.existsSync(out)) { console.error('smoke: no result'); process.exit(1); }
  const r = JSON.parse(fs.readFileSync(out, 'utf8'));
  fs.unlinkSync(out);
  console.log(JSON.stringify(r, null, 2));
  const problems = [];
  if (!r.ok) problems.push('not ok');
  if (r.errors.length) problems.push('errors: ' + r.errors.join('; '));
  if (r.groups < 6) problems.push('library groups: ' + r.groups);
  if (r.notes < 10) problems.push('notes: ' + r.notes);
  if (r.barsVisible < 1) problems.push('no bars on screen');
  if (r.coloredPixels < 10) problems.push('view not drawn');
  if (problems.length) { console.error('smoke: FAIL ' + problems.join(', ')); process.exit(1); }
  console.log('smoke: PASS' + (r.soundfont ? ' (soundfont bundled)' : ' (no soundfont: synth only)'));
});
