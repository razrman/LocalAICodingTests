'use strict';
// Draws the app icon (falling colored bars over a keyboard) with Electron and
// writes resources/icon.png and resources/icon.icns. Run: npx electron scripts/make-icon.js
const { app, BrowserWindow } = require('electron');
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');

const html = '<html><body style="margin:0;background:transparent"><canvas id=c width=1024 height=1024></canvas><script>' +
  'const c=document.getElementById("c").getContext("2d");' +
  'c.fillStyle="#101216";c.beginPath();c.roundRect(64,64,896,896,190);c.fill();' +
  'const cols=["#d73229","#f16a15","#eded31","#2cd13b","#54c4c4","#345da9","#7c50a4","#e07f96"];' +
  'const bars=[[180,250,520],[260,170,400],[340,330,600],[420,210,450],[500,120,380],[580,280,560],[660,190,470],[740,300,610],[820,230,520]];' +
  'bars.forEach((b,i)=>{c.fillStyle=cols[i%cols.length];c.beginPath();c.roundRect(b[0]-26,b[1],52,b[2]-b[1]+40,22);c.fill();});' +
  'c.fillStyle="#fff";c.beginPath();c.roundRect(130,690,764,200,30);c.fill();' +
  'c.fillStyle="#101216";[1,2,4,5,6].forEach(k=>{c.fillRect(130+k*95-26,690,52,120);});' +
  'c.fillStyle="#c9c9c9";for(let k=1;k<8;k++)c.fillRect(130+k*95.5-2,810,4,80);' +
  '<\/script></body></html>';

app.whenReady().then(async () => {
  const win = new BrowserWindow({ width: 1024, height: 1024, show: false, transparent: true, frame: false, webPreferences: { offscreen: true } });
  await win.loadURL('data:text/html,' + encodeURIComponent(html));
  await new Promise((r) => setTimeout(r, 400));
  const img = await win.webContents.capturePage({ x: 0, y: 0, width: 1024, height: 1024 });
  const outDir = path.join(__dirname, '..', 'resources');
  fs.mkdirSync(outDir, { recursive: true });
  const png = path.join(outDir, 'icon.png');
  fs.writeFileSync(png, img.resize({ width: 1024, height: 1024 }).toPNG());
  if (process.platform === 'darwin') {
    const set = path.join(outDir, 'icon.iconset');
    fs.mkdirSync(set, { recursive: true });
    for (const s of [16, 32, 128, 256, 512]) {
      execFileSync('sips', ['-z', String(s), String(s), png, '--out', path.join(set, 'icon_' + s + 'x' + s + '.png')], { stdio: 'ignore' });
      execFileSync('sips', ['-z', String(s * 2), String(s * 2), png, '--out', path.join(set, 'icon_' + s + 'x' + s + '@2x.png')], { stdio: 'ignore' });
    }
    execFileSync('iconutil', ['-c', 'icns', set, '-o', path.join(outDir, 'icon.icns')]);
    fs.rmSync(set, { recursive: true, force: true });
  }
  console.log('wrote resources/icon.png' + (process.platform === 'darwin' ? ' and icon.icns' : ''));
  app.quit();
});
