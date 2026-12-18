// Pianoroll renderer: UI, drawing, and sound. Bundled by scripts/build-renderer.js.
import { playFrameSounds, silenceSounds } from '../src/vendor/sound.ts';
import { parseSoundfont } from '../src/vendor/soundfont.ts';
import { parse } from '../src/midi.js';
import {
  Player, WORLD, LOW_KEY, KEY_COUNT, FROM_FILE, NETLOGO_RGB,
  blackKey, GM_INSTRUMENTS,
} from '../src/engine.js';

const ASSETS = 'app://pianoroll/assets/';
const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const SMOKE = params.get('smoke') === '1';
const DEMO = params.get('demo') === '1';

const errors = [];
window.__pianorollErrors = errors;
window.addEventListener('error', (e) => errors.push(String(e.message || e)));
window.addEventListener('unhandledrejection', (e) => errors.push(String((e.reason && e.reason.message) || e.reason)));

const player = new Player({ now: () => performance.now() / 1000 });
let groups = [];
let eventsSent = 0;
const pressed = new Map(); // pointer id -> pitch played from the on-screen keys

function send(events) {
  if (!events || !events.length) return;
  eventsSent += events.length;
  playFrameSounds(events);
}

function status(msg, info = false) {
  const el = $('status');
  el.textContent = msg;
  el.className = 'status show' + (info ? ' info' : '');
  clearTimeout(status.t);
  status.t = setTimeout(() => { el.className = 'status'; }, 4000);
}

function fillSelect(sel, items, value) {
  sel.innerHTML = '';
  for (const it of items) {
    const o = document.createElement('option');
    o.value = typeof it === 'string' ? it : it.value;
    o.textContent = typeof it === 'string' ? it : it.label;
    sel.appendChild(o);
  }
  if (value != null) sel.value = value;
}

async function fetchJSON(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error('missing ' + url);
  return res.json();
}

// fill-folder-chooser: the bundled library's group menu.
async function loadLibrary() {
  try {
    const m = await fetchJSON(ASSETS + 'midi/manifest.json');
    groups = (m.groups || []).map((g) => ({ value: g.slug, label: g.label }));
  } catch (e) {
    groups = [];
    status('The song library is missing: ' + e.message);
  }
  fillSelect($('folder'), groups);
}

// choose-folder: refill the file menu and load its first file.
async function chooseFolder(loadFirst = true) {
  const slug = $('folder').value;
  let files = [];
  try {
    files = (await fetchJSON(ASSETS + 'midi/' + encodeURIComponent(slug) + '/manifest.json')).files || [];
  } catch (e) {
    status('No file list for ' + slug);
  }
  fillSelect($('songfile'), files.length ? files : ['(none)']);
  if (loadFirst && files.length) await loadSelected();
}

// load-selected
async function loadSelected() {
  const slug = $('folder').value;
  const name = $('songfile').value;
  if (!name || name === '(none)') return;
  const url = ASSETS + 'midi/' + encodeURIComponent(slug) + '/' + encodeURIComponent(name);
  try {
    const res = await fetch(url);
    if (!res.ok) throw new Error('could not read ' + name);
    installSong(new Uint8Array(await res.arrayBuffer()), name);
  } catch (e) {
    status(String(e.message || e));
  }
}

function installSong(bytes, name) {
  let song;
  try {
    song = parse(bytes);
  } catch (e) {
    status(name + ': ' + (e.message || e));
    return false;
  }
  player.load(song, name);
  send(player.drain());
  $('songname').textContent = name.replace(/\.(mid|midi|kar|smf)$/i, '');
  document.title = 'Pianoroll — ' + $('songname').textContent;
  $('seek').max = String(Math.max(0.01, player.songEnd));
  $('tEnd').textContent = clock(player.songEnd);
  $('noteCount').textContent = String(player.noteCount);
  refreshTracks();
  return true;
}

function openedFile(file) {
  if (!file) return;
  if (installSong(file.bytes, file.name)) {
    const sel = $('songfile');
    const label = 'Opened: ' + file.name;
    let opt = [...sel.options].find((o) => o.dataset.opened);
    if (!opt) {
      opt = document.createElement('option');
      opt.dataset.opened = '1';
      sel.insertBefore(opt, sel.firstChild);
    }
    opt.value = '__opened__';
    opt.textContent = label;
    sel.value = '__opened__';
    status('Loaded ' + file.name, true);
  }
}

async function openDialog() {
  try {
    openedFile(await window.pianoroll.openMidi());
  } catch (e) {
    status(String(e.message || e));
  }
}

// fill-track-chooser, show-track-override, build-summary
function refreshTracks() {
  const rows = player.trackChoices();
  const trackSel = $('track');
  const keep = trackSel.value;
  fillSelect(trackSel, rows.length ? rows.map((r) => ({ value: String(r.track), label: r.label })) : [{ value: '-1', label: '(no tracks)' }]);
  if ([...trackSel.options].some((o) => o.value === keep)) trackSel.value = keep;
  showTrackOverride();
  const list = $('tracks');
  list.innerHTML = '';
  const lines = player.trackSummary();
  if (!lines.length) list.textContent = player.summaryText();
  for (const l of lines) {
    const div = document.createElement('div');
    div.textContent = l.text;
    const rgb = NETLOGO_RGB[l.color];
    div.style.color = 'rgb(' + rgb.join(',') + ')';
    list.appendChild(div);
  }
}

function showTrackOverride() {
  const t = Number($('track').value);
  const name = t >= 0 && t < player.trackOverrides.length ? player.trackOverrides[t] : FROM_FILE;
  fillSelect($('trackInstrument'), [FROM_FILE, ...GM_INSTRUMENTS], name);
}

function clock(sec) {
  const s = Math.max(0, Math.floor(sec));
  return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
}

function bindSlider(id, outId, setting, fmt) {
  const el = $(id);
  const out = $(outId);
  const apply = () => {
    const v = Number(el.value);
    out.textContent = fmt(v);
    player.set(setting, v);
    send(player.drain());
  };
  el.addEventListener('input', apply);
  out.textContent = fmt(Number(el.value));
}

function updatePlayButton() {
  const b = $('play');
  b.classList.toggle('on', player.running);
  b.innerHTML = player.running ? '&#10074;&#10074; Pause' : '&#9654; Play';
}

function toggle() {
  if (!player.loaded) return;
  player.toggle();
  send(player.drain());
  updatePlayButton();
}

function seekBy(d) {
  player.seek(player.songTime + d);
  send(player.drain());
}

function wireUI() {
  $('play').addEventListener('click', toggle);
  $('stop').addEventListener('click', () => { player.stop(); send(player.drain()); updatePlayButton(); });
  $('open').addEventListener('click', openDialog);
  $('folder').addEventListener('change', () => chooseFolder(true));
  $('songfile').addEventListener('change', () => { if ($('songfile').value !== '__opened__') loadSelected(); });
  bindSlider('tempo', 'tempoOut', 'tempoScale', (v) => v.toFixed(2));
  bindSlider('volume', 'volumeOut', 'volume', (v) => String(v));
  bindSlider('look', 'lookOut', 'lookAhead', (v) => v.toFixed(1));
  bindSlider('reverbLevel', 'reverbOut', 'reverbLevel', (v) => String(v));
  bindSlider('vibratoDepth', 'vibratoOut', 'vibratoDepth', (v) => String(v));
  $('reverb').addEventListener('change', (e) => { player.set('reverb', e.target.checked); send(player.drain()); });
  $('vibrato').addEventListener('change', (e) => { player.set('vibrato', e.target.checked); send(player.drain()); });
  fillSelect($('instrument'), [FROM_FILE, ...GM_INSTRUMENTS], FROM_FILE);
  $('instrument').addEventListener('change', (e) => { player.set('instrument', e.target.value); send(player.drain()); refreshTracks(); });
  $('track').addEventListener('change', showTrackOverride);
  $('trackInstrument').addEventListener('change', (e) => {
    player.setTrackInstrument(Number($('track').value), e.target.value);
    send(player.drain());
    refreshTracks();
  });
  const seek = $('seek');
  seek.addEventListener('input', () => { player.seek(Number(seek.value)); send(player.drain()); });
  window.addEventListener('keydown', (e) => {
    if (e.target && (e.target.tagName === 'SELECT' || e.target.tagName === 'INPUT') && e.target.type !== 'range' && e.target.type !== 'checkbox') return;
    if (e.code === 'Space') { e.preventDefault(); toggle(); }
  });
  window.pianoroll.onMenu((action) => {
    if (action === 'open') openDialog();
    else if (action === 'toggle') toggle();
    else if (action === 'stop') { player.stop(); send(player.drain()); updatePlayButton(); }
    else if (action === 'back') seekBy(-5);
    else if (action === 'forward') seekBy(5);
    else if (action === 'about') status('Songs: public domain piano rolls and scores (1930 or earlier). Sounds: FluidR3 GM soundfont (MIT, Frank Wen). Pianoroll is a port of GoNetLogo PianorollV2.', true);
  });
  window.pianoroll.onOpenFile(openedFile);
  const wrap = $('viewWrap');
  wrap.addEventListener('dragover', (e) => { e.preventDefault(); wrap.classList.add('dragging'); });
  wrap.addEventListener('dragleave', () => wrap.classList.remove('dragging'));
  wrap.addEventListener('drop', async (e) => {
    e.preventDefault();
    wrap.classList.remove('dragging');
    const f = e.dataTransfer.files[0];
    if (f) openedFile({ name: f.name, bytes: new Uint8Array(await f.arrayBuffer()) });
  });
  window.addEventListener('beforeunload', () => silenceSounds());
}

// ----- drawing: the 88-key view, x 0..87 (MIDI 21..108, A0..C8) by pycor 0..68 -----
const canvas = $('view');
const ctx = canvas.getContext('2d');
const COLS = KEY_COUNT;
const ROWS = WORLD.maxPycor - WORLD.minPycor + 1;
let ps = 5; // vertical scale: CSS px per world row
let psx = 5; // horizontal scale: CSS px per key column (the 88 keys fill the stage width)
let dpr = 1;

// The pedal bar under the keys is a share of the canvas height, kept compact.
const pedalBar = $('pedalBar');
function pedalBarHeight(canvasH) { return Math.round(Math.max(44, Math.min(76, canvasH * 0.12))); }

function resize() {
  const wrap = $('viewWrap');
  dpr = window.devicePixelRatio || 1;
  // The 88 keys span the full stage width; the roll + keys use the stage height
  // left above the compact pedal bar, without scrolling.
  const cw = Math.floor(wrap.clientWidth);
  let ch = wrap.clientHeight;
  for (let i = 0; i < 3; i++) ch = Math.floor(wrap.clientHeight - pedalBarHeight(ch));
  psx = cw / COLS;
  ps = ch / ROWS;
  canvas.style.width = cw + 'px';
  canvas.style.height = ch + 'px';
  canvas.width = Math.floor(cw * dpr);
  canvas.height = Math.floor(ch * dpr);
  const bh = pedalBarHeight(ch);
  pedalBar.style.width = cw + 'px';
  pedalBar.style.height = bh + 'px';
  pedalBar.style.setProperty('--bh', bh + 'px');
}

const px = (x) => (x - WORLD.minPxcor) * psx; // left edge of patch column x
const py = (y) => (WORLD.maxPycor + 0.5 - y) * ps; // screen y of world y
const rgb = (c, a = 1) => 'rgba(' + c[0] + ',' + c[1] + ',' + c[2] + ',' + a + ')';

function draw() {
  const v = player.view();
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = '#000';
  ctx.fillRect(0, 0, COLS * psx, ROWS * ps);
  // draw-keyboard and light-keys: rows 0..4. Black keys are black on rows 2..4.
  const keyTop = py(4.5);
  const keyH = 5 * ps;
  const userKeys = new Set(pressed.values());
  for (let x = 0; x < KEY_COUNT; x++) {
    const pitch = x + LOW_KEY;
    const lit = v.lit.get(x);
    const mine = userKeys.has(pitch);
    if (lit != null || mine) {
      ctx.fillStyle = lit != null ? rgb(NETLOGO_RGB[lit]) : '#bdbdbd';
      ctx.fillRect(px(x), keyTop, psx, keyH);
    } else {
      ctx.fillStyle = '#fff';
      ctx.fillRect(px(x), keyTop, psx, keyH);
      if (blackKey(pitch)) {
        ctx.fillStyle = '#000';
        ctx.fillRect(px(x), keyTop, psx, 3 * ps);
      }
    }
    if (psx >= 4 && (pitch % 12 === 0 || pitch % 12 === 5)) {
      ctx.fillStyle = 'rgba(0,0,0,0.28)';
      ctx.fillRect(px(x), keyTop + 3 * ps, Math.max(1, psx * 0.08), 2 * ps);
    }
  }
  // Octave guides above the keys (C of each octave), very faint.
  ctx.fillStyle = 'rgba(255,255,255,0.05)';
  for (let x = 0; x < KEY_COUNT; x++) if ((x + LOW_KEY) % 12 === 0) ctx.fillRect(px(x), 0, 1, keyTop);
  // draw-bar: each note in the window is a pen line from its start to its end.
  const w = Math.max(2, psx * 0.62);
  ctx.lineCap = 'round';
  for (const b of v.bars) {
    const c = NETLOGO_RGB[b.color];
    const cx = px(b.x) + psx / 2;
    const yTop = py(b.y1);
    const yBot = py(b.y0);
    ctx.fillStyle = rgb(c);
    ctx.fillRect(cx - w / 2, yTop, w, Math.max(1, yBot - yTop));
  }
  updatePedalBar(v.pedals);
  $('songTime').textContent = v.songTime.toFixed(2);
  $('tNow').textContent = clock(v.songTime);
  const seek = $('seek');
  if (document.activeElement !== seek) seek.value = String(v.songTime);
}

// Clicking a key plays it with the instrument menu's choice (piano when "from file").
function pitchAt(e) {
  const r = canvas.getBoundingClientRect();
  const x = Math.floor((e.clientX - r.left) / (r.width / COLS)) + WORLD.minPxcor;
  const y = WORLD.maxPycor + 0.5 - (e.clientY - r.top) / (r.height / ROWS);
  if (y > 4.5 || x < 0 || x >= KEY_COUNT) return null;
  return x + LOW_KEY;
}

function keyInstrument() {
  const name = player.settings.instrument;
  const i = GM_INSTRUMENTS.indexOf(name);
  return i < 0 ? 0 : i;
}

function wireKeys() {
  canvas.addEventListener('pointerdown', (e) => {
    const pitch = pitchAt(e);
    if (pitch == null) return;
    canvas.setPointerCapture(e.pointerId);
    pressed.set(e.pointerId, pitch);
    send([{ kind: 'start-note', instrument: keyInstrument(), note: pitch, velocity: 100, duration: 0, drum: 0 }]);
  });
  const release = (e) => {
    const pitch = pressed.get(e.pointerId);
    if (pitch == null) return;
    pressed.delete(e.pointerId);
    send([{ kind: 'stop-note', instrument: keyInstrument(), note: pitch, velocity: 0, duration: 0, drum: 0 }]);
  };
  canvas.addEventListener('pointerup', release);
  canvas.addEventListener('pointercancel', release);
}

// The three pedals under the keyboard, in piano order: soft, sostenuto, sustain.
const pedalEls = {};
for (const el of pedalBar.querySelectorAll('.pedal')) pedalEls[el.dataset.pedal] = el;
const pedalShown = { soft: null, sostenuto: null, sustain: null };
function updatePedalBar(pedals) {
  for (const kind of Object.keys(pedalShown)) {
    const down = !!(pedals && pedals[kind]);
    if (pedalShown[kind] === down) continue;
    pedalShown[kind] = down;
    pedalEls[kind].classList.toggle('down', down);
    pedalEls[kind].setAttribute('aria-pressed', String(down));
  }
}

let wasRunning = false;
function frame() {
  send(player.step());
  if (wasRunning !== player.running) {
    wasRunning = player.running;
    updatePlayButton();
  }
  draw();
  requestAnimationFrame(frame);
}

async function selfTest() {
  // Smoke test: load the first song, play three seconds, report.
  const started = performance.now();
  while (!player.loaded && performance.now() - started < 8000) await new Promise((r) => setTimeout(r, 50));
  const loadedName = player.songName;
  player.play();
  send(player.drain());
  await new Promise((r) => setTimeout(r, 3000));
  const v = player.view();
  const timeAfter = player.songTime;
  player.pause();
  send(player.drain());
  let soundfont = false;
  let sampleDecoded = false;
  try {
    const res = await fetch(ASSETS + 'soundfont/v1/0.gms');
    soundfont = res.ok;
    if (res.ok) {
      const bank = parseSoundfont(new Uint8Array(await res.arrayBuffer()));
      const ac = new AudioContext();
      const region = bank.regions[0];
      const buf = await ac.decodeAudioData(region.audio.slice().buffer);
      sampleDecoded = buf.duration > 0;
      await ac.close();
    }
  } catch (e) { errors.push('soundfont: ' + (e.message || e)); }
  const img = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
  let colored = 0;
  for (let i = 0; i < img.length; i += 16) {
    const r = img[i], g = img[i + 1], b = img[i + 2];
    if (!(r === g && g === b)) colored++;
  }
  await window.pianoroll.smokeResult({
    ok: errors.length === 0 && player.loaded && timeAfter > 1.5 && eventsSent > 0,
    errors, song: loadedName, notes: player.noteCount, groups: groups.length,
    songTime: timeAfter, eventsSent, barsVisible: v.bars.length, coloredPixels: colored, soundfont, sampleDecoded,
  });
}

async function demo() {
  // Screenshot mode: a song with several colored tracks, a few seconds in.
  $('folder').value = 'classical';
  await chooseFolder(false);
  const sel = $('songfile');
  const pick = [...sel.options].find((o) => /^rvalkyri|^bolero|^deb_clai/i.test(o.value)) || sel.options[0];
  sel.value = pick.value;
  await loadSelected();
  player.play();
  await new Promise((r) => setTimeout(r, 9000));
  await window.pianoroll.demoReady();
}

async function main() {
  wireUI();
  wireKeys();
  resize();
  new ResizeObserver(resize).observe($('viewWrap'));
  send(player.drain());
  await loadLibrary();
  if (groups.length) await chooseFolder(true);
  requestAnimationFrame(frame);
  if (SMOKE) selfTest();
  else if (DEMO) demo();
}

main();
