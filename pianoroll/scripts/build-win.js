'use strict';
// Builds the Windows x64 NSIS installer (Pianoroll-Setup-<version>-x64.exe).
// Works on Windows, macOS, and Linux: electron-builder downloads its own NSIS.
//
// publish: 'never' so a CI build on a tag (GitHub Actions sets CI) never uploads
// to a release by itself; the workflow attaches the exe explicitly.
// The sample banks must be present first: npm run dist:win runs fetch-soundfont.
const path = require('path');
const fs = require('fs');
const { build, Platform, Arch } = require('electron-builder');
const pkg = require('../package.json');

const root = path.join(__dirname, '..');
const banks = path.join(root, 'assets', 'soundfont', 'v1');
if (!fs.existsSync(path.join(banks, '0.gms')) || !fs.existsSync(path.join(banks, 'drums.gms'))) {
  console.error('Sample banks missing from assets/soundfont/v1. Run: npm run fetch-soundfont');
  process.exit(1);
}

build({ targets: Platform.WINDOWS.createTarget(['nsis'], Arch.x64), config: pkg.build, projectDir: root, publish: 'never' })
  .then((out) => { console.log(out.join('\n')); })
  .catch((e) => { console.error(e); process.exit(1); });
