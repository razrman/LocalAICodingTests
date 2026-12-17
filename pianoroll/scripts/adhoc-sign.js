'use strict';
// afterPack: ad-hoc sign the macOS app. Pianoroll needs no privacy
// permissions (no Accessibility, Screen Recording, or microphone), so a
// stable signing identity buys nothing and ad-hoc keeps the build portable.
const { execFileSync } = require('child_process');
const path = require('path');

exports.default = async function afterPack(context) {
  if (context.electronPlatformName !== 'darwin') return;
  const app = path.join(context.appOutDir, context.packager.appInfo.productFilename + '.app');
  execFileSync('/usr/bin/codesign', ['--force', '--deep', '--sign', '-', '--identifier', context.packager.appInfo.id, app], { stdio: 'inherit' });
  execFileSync('/usr/bin/codesign', ['--verify', '--deep', '--strict', app], { stdio: 'inherit' });
  console.log('  • ad-hoc signed', path.basename(app));
};
