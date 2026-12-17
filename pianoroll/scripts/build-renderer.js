'use strict';
// Bundles renderer/app.js (and the GoNetLogo sound code it imports) into gen/app.js.
const path = require('path');
const esbuild = require('esbuild');

const root = path.join(__dirname, '..');
esbuild.buildSync({
  entryPoints: [path.join(root, 'renderer', 'app.js')],
  outfile: path.join(root, 'gen', 'app.js'),
  bundle: true,
  format: 'iife',
  platform: 'browser',
  target: ['chrome130'],
  sourcemap: 'inline',
  logLevel: 'warning',
  // soundfont.ts reads import.meta.env.VITE_SOUNDFONT_BASE (a Vite setting in GoNetLogo).
  // Here it points at the samples bundled inside the app.
  define: { 'import.meta.env': JSON.stringify({ VITE_SOUNDFONT_BASE: 'app://pianoroll/assets/soundfont/v1/' }) },
});
console.log('built gen/app.js');
