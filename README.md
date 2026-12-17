# LocalAICodingTests

Experiments in writing real code with **local LLMs** running on home hardware, across four languages: **Go, Rust, Python and Zig**.

The goal is to find out, with evidence, which local models can produce code that actually compiles, runs and passes tests in each language, how many fix rounds they need, and how fast they are.

## Setup

- **Main machine:** Mac mini M5 Pro, 64 GB unified memory
- **Model server:** [Jan](https://jan.ai) Local API Server (OpenAI-compatible `/v1` API), with standalone `llama.cpp` for architectures Jan can't load yet
- **Current best local coder (from earlier NetLogo tests):** Qwen3.8-27B (UD-IQ4_XS), thinking turned off with `chat_template_kwargs: {"enable_thinking": false}`, about 32 tok/s

## Method

Each test follows the same loop:

1. Send the model a task plus a language primer (syntax notes and common mistakes, such as "this is not Python").
2. Ask for code only, in a single fenced block.
3. Extract the code, then build, run and test it with the language's own toolchain.
4. If it fails, give the model **one** fix round with the exact compiler or test errors.
5. Record pass or fail, fix rounds, tokens, tokens per second and wall time.

Every request, response and extracted file is saved per run so results can be reproduced. Code is never trusted until it runs.

## Layout

```
go/       Go tasks and results
rust/     Rust tasks and results
python/   Python tasks and results
zig/      Zig tasks and results
harness/  Scripts to send prompts, extract code and check it
results/  Summary tables across models and languages
```

## Projects built during the tests

Small apps written on the Mac while testing local models:

- [chrome-word-replace/](chrome-word-replace/): Chrome/Brave (Manifest V3) extension that replaces up to 8 words with other words on the open page, keeping capitalization and page formatting, with a per-row match count. Load it unpacked from `chrome://extensions`.
- [pianoroll/](pianoroll/): standalone Electron falling-note MIDI player, a self-contained port of GoNetLogo's PianorollV2 model. Bundled song library and FluidR3 instrument samples, so it plays offline; File > Open for your own MIDI files.
- [onscreen-keyboard/](onscreen-keyboard/): Electron on-screen keyboard for Windows, macOS and Linux that never steals focus. QWERTY + number row and a symbols layout, OS-aware Cmd/Ctrl Copy, Cut, Paste, Select All and Undo buttons, and a clipboard history dropdown with a Paste button per entry. See its README for the macOS Accessibility permission.

## Notes

- Secrets such as API keys are never committed to this repo.
- Zig is expected to be the hardest language, since models have seen the least of it and its syntax changes between versions.
