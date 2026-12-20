# Pianoroll (desktop)

Pianoroll is a standalone desktop MIDI player that shows a song as a falling-note piano roll. It is a self-contained Electron port of **PianorollV2**, the GoNetLogo model in [razrman/GoNetLogo](https://github.com/razrman/GoNetLogo) (models/gnl/PianorollV2.nlogox). It needs no GoNetLogo server, no NetLogo engine, and no network: the MIDI library and the instrument samples ship inside the app.

![Pianoroll playing a song](docs/pianoroll.png)

## Features

Everything PianorollV2 does:

- **Falling-note roll** over a standard 88-key piano keyboard, MIDI 21 (A0) through 108 (C8), spanning the full width of the view (pycor 0..68). Bars fall onto the keyboard and each key lights up in its note's color while it sounds. Each track has its own color: red, orange, yellow, lime, cyan, blue, violet, magenta, pink, green, turquoise, sky.
- **Notes outside the 88 keys** (below A0 or above C8) still play, but are not drawn on the roll and do not light a key.
- **Pedal bar** under the keyboard: three brass grand-piano pedals in piano order, soft (una corda, CC 67) on the left, sostenuto (CC 66) in the middle and sustain (damper, CC 64) on the right. A pedal dips down with a shorter shadow and a gold glow, and its label lights up, while it is held, with an 80 ms transition so quick pedaling stays crisp.
- **Song library**: the same 297 public domain piano rolls and scores as GoNetLogo, in the same folders (fox trot, jazz, ragtime, blues, Joplin, unclassified, classical). Picking a folder fills the file menu; picking a file loads it.
- **MIDI parsing**: format 0 and format 1, running status, tempo changes, note on/off, program changes, pitch bend with the RPN 0 bend range, modulation, volume and expression, plus sustain, sostenuto and soft pedals. Sustain and sostenuto are already in the note lengths. This is a line-by-line port of GoNetLogo's Go parser (pkg/nl/ext/midi/smf.go).
- **Playback on the audio clock**: musical time follows the wall clock scaled by the tempo, and the next 0.15 seconds of notes are scheduled with WebAudio, so a slow frame does not bunch notes. Pitch bend, mod wheel and loudness changes ride along as timed controls.
- **Sound**: the FluidR3 General MIDI soundfont, one sample bank per instrument plus the standard drum kit, with natural release tails, a piano damper release, vibrato (soundfont LFOs) and a hall reverb. Until a bank has loaded (or if the banks are missing) the built-in oscillator synth plays. The sound engine is GoNetLogo's own browser audio code (frontend/src/sound.ts and soundfont.ts), copied unchanged into src/vendor.
- **Controls** from the model: play/pause, tempo scale (0.25 to 2), volume, look ahead (2 to 16 seconds), reverb switch and level, vibrato switch and depth, an instrument menu that changes every track still "from file", and per-track instrument overrides. The tracks monitor lists one line per track in that track's color: track number, the instrument that will play (with the file's program in parentheses when it differs), channel, note count and pedals. Song time and note count monitors.

Desktop extras:

- **File > Open MIDI File…** (Cmd+O), drag and drop onto the roll, double-click a .mid in Finder (the app registers .mid, .midi and .kar), and File > Open Recent.
- **Seek bar**, Stop (rewind), and Back/Forward 5 seconds (Cmd+Left/Right). Space plays or pauses.
- **Clickable keyboard**: click a key to play it with the selected instrument (piano when "from file").
- **Record MP4 / MP3**: pick **Video (MP4)** (records the whole window with synced H.264/AAC sound) or **Audio (MP3)** (192 kbps MP3), click the red-square **Record** button to arm recording, then press **Play**. Recording follows Pause/Resume and stops automatically at the end of the song (or when you click **Stop**), showing a **Download MP4** / **Download MP3** button to save the file.

## Run it

~~~bash
cd pianoroll
npm install
npm start        # builds the renderer, fetches the sample banks once, opens the app
~~~

npm start downloads the FluidR3 sample banks (about 15 MB, MIT) into assets/soundfont/v1 the first time. After that the app runs fully offline. They are not committed to git. To copy them from a folder instead of downloading, set PIANOROLL_SOUNDFONT_SRC=/path/to/v1. If they cannot be fetched, the app still plays on its oscillator synth.

## Test

~~~bash
npm test               # MIDI parser, player/scheduler, and sound-event tests (node --test)
npm run test:smoke     # launches the Electron app, plays 3 s of the first song, checks the result
npm run test:smoke:app # the same against the built dist/mac-arm64/Pianoroll.app
~~~

## Build the macOS app

~~~bash
npm run dist:mac
~~~

This writes dist/mac-arm64/Pianoroll.app and dist/Pianoroll-1.0.0-arm64.dmg (Apple Silicon). The sample banks and the MIDI library are bundled inside the app. The app is ad-hoc signed (scripts/adhoc-sign.js): it asks for no privacy permissions, so a stable signing identity is not needed. Because it is not notarized, the first launch on another Mac needs right-click > Open. The icon is drawn by npm run icon.

## Build the Windows installer

`npm run dist:win` builds `dist/Pianoroll-Setup-1.0.0-x64.exe`, an NSIS installer for 64-bit Windows. It works on the Mac too, because electron-builder downloads its own NSIS tools. It fetches the sample banks first and bundles them, with the song library, so the installed app plays offline. The installer is unsigned.

The GitHub Actions workflow `.github/workflows/build-pianoroll-windows.yml` builds the same exe on a `windows-latest` runner: `npm ci`, `npm test`, fetch the sample banks, `npm run dist:win`. It then checks the exe name and that all 129 sample banks are bundled, and saves the exe as a workflow artifact for 30 days. It runs when started by hand (workflow_dispatch), on pull requests that change `pianoroll/**` or the workflow, and when a `pianoroll-v*` tag is pushed. On a tag it attaches the exe to that tag's GitHub release without replacing an existing one, and the tag must match the version in `pianoroll/package.json` (for example `pianoroll-v1.0.0`). The macOS DMG is still built on the Mac.

## Layout

~~~
main.js            Electron main process: window, menus, File > Open, app:// scheme for bundled files
preload.js         the small API the page may use (open a file, menu actions)
renderer/          index.html, styles.css, app.js (UI, drawing, keyboard)
src/midi.js        Standard MIDI File parser (port of GoNetLogo smf.go and the midi extension)
src/engine.js      the PianorollV2 player (port of the model's procedures)
src/instruments.js General MIDI program names
src/recording.js   recording state machine and filename/dimension helpers
src/vendor/        GoNetLogo's sound.ts and soundfont.ts, unchanged (bundled with esbuild)
assets/midi/       the song library and its manifests
scripts/           renderer build, soundfont fetch, Windows build, smoke test, icon, ad-hoc signing
test/              node --test suites
~~~

## Differences from the GoNetLogo model

- Setup runs on launch, and the first song of the first folder is loaded.
- Pause keeps the song time; Stop rewinds. Play after the end of the roll starts again from the beginning, as in the model.
- Bars are drawn a little wider than the model's 1.5-pixel pen so they stay visible on a large window.
- The model's frame-rate slider and tick counter are gone; the roll redraws every display frame.

## License

GPL-2.0, the same as GoNetLogo, because the sound engine and the parser are taken from it. See LICENSE and THIRD_PARTY.md for the soundfont (MIT), the MIDI files, and the bundled FFmpeg binary (GPL-3.0, via ffmpeg-static, invoked as a separate subprocess).
