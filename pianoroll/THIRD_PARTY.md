# Third-party material

## GoNetLogo

src/vendor/sound.ts and src/vendor/soundfont.ts are copied unchanged from
[razrman/GoNetLogo](https://github.com/razrman/GoNetLogo) (frontend/src). src/midi.js and
src/engine.js are ports of GoNetLogo's pkg/nl/ext/midi and models/gnl/PianorollV2.nlogox.
GoNetLogo is licensed under the GNU General Public License, version 2 (see LICENSE).

## Fluid Release 3 General MIDI SoundFont

The instrument samples that scripts/fetch-soundfont.js downloads, and that the built app
bundles, are derived from FluidR3_GM.sf2, Release 3 of Frank Wen's Fluid soundfont, as
prepared for GoNetLogo (one General MIDI program per file, mono MP3 zones).

- Copyright (c) 2000-2002, 2008 Frank Wen <getfrank@gmail.com>
- Copyright (c) 2008 Toby Smithe
- License: MIT
- Source package: Debian fluid-soundfont-gm 3.1-6
- SHA-256 of FluidR3_GM.sf2: 74594e8f4250680adf590507a306655a299935343583256f3b722c48a1bc1cb0

Permission is hereby granted, free of charge, to any person obtaining a copy of this
software and associated documentation files (the "Software"), to deal in the Software
without restriction, including without limitation the rights to use, copy, modify, merge,
publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons
to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or
substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED,
INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR
PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE
FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
DEALINGS IN THE SOFTWARE.

## MIDI files

assets/midi is GoNetLogo's MIDI library (assets/midi in that repository, mirrored from its
S3 bucket). Most files are public domain piano rolls and scores published in 1930 or
earlier, from pianorollmusic.org and the Mutopia Project. A few older files that were in
the library before it was regrouped may not be public domain (GoNetLogo lists Mister
Sandman, All American Girl, Shuffle Off To Buffalo, The Old Piano Roll Blues, and N64 Love).

## FFmpeg (via ffmpeg-static)

The built app bundles a static FFmpeg binary via
[ffmpeg-static](https://github.com/eugeneware/ffmpeg-static) (package version 5.3.0,
binary release `b6.1.1`), unpacked alongside `app.asar` and invoked as a separate
subprocess to encode MP4 (H.264/AAC) and MP3 recordings.

- FFmpeg: https://ffmpeg.org/
- Static binary build & release info: https://github.com/eugeneware/ffmpeg-static
- License: GNU General Public License, version 3 (GPL-3.0), per the bundled static build's
  configuration (including GPL-licensed codecs such as x264)
