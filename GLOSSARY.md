# Glossary

A running dictionary of short, distinctive nicknames for the strategies, models, tests, scripts and machines we use.
Use these names consistently in chats so past conversations can be found again with a keyword search.
Add new terms as they come up: pick a short, unusual token that won't match everyday words.

Results below are two-year totals for 2025 and 2026 unless noted. For the options work, fills sell at the bid and buy back in-the-money calls at the 15:55 ask on expiry day.

## Option strategies (TSLA covered calls, `python/OptionAnalysis/`)

Context: a retirement account, so calls are written against shares owned and no LEAPs are used. The Mac copy lives in `~/Projects/OptionAnalysis`.

| Term | Meaning | Where / details |
|---|---|---|
| **Wed104** | Baseline and chosen rule. Every Wednesday, sell 5 weekly calls expiring the following Friday at the first listed strike at or above 104% of spot, and hold to expiry. | Two-year total $72.6k ($29,399 in 2025, $43,249 in 2026). John decided to stick with this rule. |
| **BiMon10** | Every other Monday, sell 10 calls for the Friday after next (2nd weekly), 104% strike, held to expiry. | Two-year total $108.6k to $139.0k (A/B phases as a range). `backtest/biweekly_monday.py`, `reports/biweekly_monday/` |
| **Wing110** | Wed104 plus a protective long call wing at 110% of spot. | Two-year total $16k to $44k. The wing cost 44–77% of the premium. `backtest/biweekly_wing.py` |
| **WedRoll8** | Every Wednesday, sell 8 calls (~9 days out, 104% strike) and buy the batch back the next Wednesday, whether it is in or out of the money. | Two-year total $21.3k. Worst week −$38.7k, max drawdown $70.8k. `backtest/wed_roll8.py`, `reports/wed_roll8/`, commit 15e87ab |
| **BiWed8** | Every other Wednesday, sell 8 calls (~9 days out, 104% strike), held to expiry. | Two-year total $31.2k to $72.2k. `backtest/wed_biweekly8.py`, `reports/wed_biweekly8/`, commit 496f216 |
| **Thursday2000** | Every Thursday at 10:00 ET, first buy back the prior week's calls at the ask, then sell 5 calls at the strike whose bid brings in about $2,000–2,200 total (aiming to buy back at $200 or less), so the OTM % adjusts with IV. | Backtest Dec 2024 to Nov 2026 (103 weeks): −$142/week held to expiry, −$304/week with buyback first, vs Wed104 at +$772 and +$85/week under the same 10:00 ET rules. Average OTM 6.3% vs 4.4%. No edge over fixed 104%. `backtest/wed_premium_target.py`, `reports/wed_premium_target/` |
| **RollCredit** | Wed104, but on expiry day roll in-the-money calls one week out when that can be done for a credit, instead of buying them back. 10-contract cap. | $111.6k at bid/ask, $51.1k at mid (baseline at mid: $85.5k). `backtest/wed_roll_credit.py`, `reports/wed_roll_credit/`, commit 20e5f45. John judged the roll variants too complex. |
| **PhaseRange** | For rules that sell every other week, the two possible starting weeks (phases A and B) are reported as a low-to-high range, not as two separate strategies. | John: "Don't bother with AB." |
| **OPRA cache** | Databento OPRA `cbbo-1m` quote cache used for the backtests. Covers strikes within ±20% of spot and only the next 2 weekly expirations, so 2-week rolls can't be tested. | `collector/databento_probe.py`. Don't buy new data without asking. |
| **Yahoo spots** | TSLA spot prices from the Yahoo chart API (hourly bars). | Used by the backtest scripts. |
| **CC page** | The "TSLA covered calls" Page summarizing the results. | https://cursor.com/canvas/store-2fe0d51d-383d-40b6-bc19-baa988459c42/d203db71-0053-4872-8c6f-7b797359ce93 |

### Other option studies in the repo

| Term | Meaning | Where / details |
|---|---|---|
| **StrikeSweep** | Plain 10:00 ET hold-to-expiry rule with the strike swept from 103% to 110% of spot; the source of the 104% strike. | `backtest/strike_distance_sweep.py` |
| **FGStrike** | Fear/greed-adjusted strike: move the strike further out when the fear & greed score is high. | `backtest/fg_indicator.py`, `backtest/fg_strike_rule.py` |
| **FearWiden** | High-fear study: widen the strike or sit out when the fear & greed score is low, with a 2025 out-of-sample test. | `backtest/fear_widen_skip.py`, `fear_oos_2025.py`, `fear_permutation_check.py`, `fear_recovery_study.py` |
| **FriBuyback** | Buy back calls on expiry Friday afternoon instead of letting them expire. | `backtest/friday_buyback.py`, `friday_week_detail.py`, `friday_weekend_gaps.py` |
| **WedBreakeven** | On the Wednesday of expiry week, buy back if spot is at or above strike plus premium received. | `backtest/wednesday_breakeven_buyback.py` |
| **AfterLoss** | The week after a losing week, widen the strike or skip. | `backtest/after_losing_week.py` |
| **AssignAcct** | Assignment-account view: ITM calls mean shares are called away and rebought; compared with buy-and-hold. | `backtest/assignment_account.py` |
| **MomentumFilter** | Study of "uptrend, so sit out" momentum filters. | `backtest/momentum_filter_study.py` |

## Local AI coding (NetLogo and other languages)

The test harness lives in `~/Projects/llm-test` on the Mac mini M5 Pro.

| Term | Meaning | Where / details |
|---|---|---|
| **GA test** | The NetLogo genetic-algorithm prompt used to rate local models. | `~/Projects/llm-test` |
| **Fresh** | First try: the model's first answer to the GA test, with no corrections. | |
| **Fix round** | One retry in which the model is given the checker errors from its first answer. | |
| **Checkers** | The scripts that check generated NetLogo code. | `check.sh`, `check-nlogo.sh` in `~/Projects/llm-test` |
| **Primer v2** | The stronger NetLogo primer used as the system prompt. | `system-prompt-v2.md` in `~/Projects/llm-test` |
| **Q38** | Qwen3.8-27B (UD-IQ4_XS) in Jan, thinking off (`chat_template_kwargs: {"enable_thinking": false}`). Best NetLogo model: passes the GA test on the first try at about 32 tok/s. 13 GB file. | Jan on the Mac |
| **QCoder32** | Qwen2.5-Coder-32B (IQ4_XS), the backup model. Gets there with one fix round, and is slower. | Jan on the Mac |
| **Q4A3** | Qwen4-35B-A3B, released Dec 3 2026, run on Homebrew llama.cpp 1.1.1 (`llama serve` on 127.0.0.1:8080). Its chat template accepts `reasoning_effort` off, low, high or xhigh. | `~/Projects/llm-test/qwen4/` (`RESULTS.md`) |
| **Q4A3-IQ4** | The IQ4_XS quant of Q4A3 (Jan's file). 63–74 tok/s, about 24 GB peak memory; inconsistent on the GA test. | `server-iq4xs.cmd` |
| **Q4A3-Q4KM** | The Q4_K_M quant of Q4A3. No first-try passes on the GA test; 3 of 6 runs passed after the fix round. | `start-q4km.sh`, `run-q4km-set.sh`, `~/models/Qwen4-35B-A3B-GGUF/` |
| **MTP** | Multi-token-prediction speculative decoding in llama.cpp: `--spec-type draft-mtp --spec-draft-n-max 3 --spec-draft-model <MTP Q8_0 sidecar file>`. Roughly 1.4–1.9 times faster, about 2 GB more memory. | Q4A3 runs |
| **np2** | One llama.cpp server with 2 parallel slots (`-np 2`), tested against running two separate Q38 servers at the same time. | `~/Projects/llm-test/dual27b/` |
| **JanAPI** | Jan.ai Local API Server on the Mac, port 1337, API key required (key kept in secure storage, never in this repo). Reached over the VPN at `http://10.8.0.15:1337/v1`. | |

## On-Screen Keyboard (`onscreen-keyboard/`)

| Term | Meaning | Where / details |
|---|---|---|
| **EdPanel** | The built-in text editor in the bottom expansion bar (v1.2.0). Keys go into it while it's open in Active mode. Select All, Copy, Paste, Undo, Clear and Send. | `renderer/editor.js`, `src/editorModel.js` |
| **EdActive** | The rule that opening EdPanel switches to Active mode and closing it puts back the previous mode, and that keys go to the editor only when it's open, in Active mode, not sending and not covered by the calculator. | `src/editorMode.js` |
| **SugRail** | The horizontal word-suggestion carousel, since 1.2.4 in a strip directly above the keys and always shown (it served only the editor before): at most 5 candidates while a word is being typed, trimmed by a confidence cut-off; after a space, up to 3 strong next-word followers of the previous word, otherwise empty. | `renderer/editor.js` |
| **GramRank** | Offline suggestion ranking: word frequency, bigrams, a second-order HMM part-of-speech tagger, verb→adverb collocations, subject–verb and a/an agreement. "The two dogs barked f" → fiercely, furiously, frantically, ferociously. | `src/predictor.js`, `src/collocations.js` |
| **PhoneKey** | Soundex taken after a phonetic clean-up (ph→f, silent gh, silent final e, kn→n, ...), used for sound-alike fixes such as fone→phone and nite→night. | `phoneticKey()` in `src/predictor.js` |
| **LexBuild** | The dev-time pipeline that builds `src/lexiconData.js` from SCOWL sizes 10–50 plus 68 public-domain Gutenberg books (the **osk-corpus**, `~/Projects/osk-corpus` on MacMini5, not committed), tagged with compromise. | `scripts/fetch-corpus.sh`, `scripts/build-lexicon.js` |
| **HumanSend** | EdPanel's Send button. It refocuses the app that was in front before Active mode, switches to Typing mode and types the text one key at a time (40–150 ms gaps, pauses after spaces and punctuation). Esc or Stop cancels it. | `src/humanTyper.js`, `src/frontApp.js` |
| **EdDemo** | The `OSK_EDITOR_DEMO=<folder>` verification run. It clicks on-screen keys, picks suggestions, uses Select All and Copy (plus Send when `OSK_EDITOR_DEMO_SEND=1`), and saves window captures. | `runEditorDemo()` in `main.js` |
| **TypeTo** | The 1.2.4 on/off switch in the top bar labelled with the live target app, e.g. "Type to: TextEdit" or "Type to: Notepad". On = Typing mode (keys go to that window), off = Active mode (keyboard takes focus, orange outline). Shows "Type to: (no window)" when unknown. | `src/targetName.js`, `main.js` |
| **LiveSug** | 1.2.4: with the editor closed, the suggestion strip follows the word typed into the other app; tapping a suggestion types the rest of the word plus a space through Send's safe path. | `src/typedWord.js`, `renderer/editor.js` |
| **WinBuild Action** | The GitHub Actions workflow `build-windows.yml` in PointAndClickBoard that builds only the Windows x64 installer on a windows-latest runner (tests, then `npm run dist:win`). It saves the exe as a **workflow artifact**, a downloadable file kept with the run for 30 days and listed on the run's page under Actions. On a `v*` tag push it also attaches the exe to that release without replacing an existing one. The macOS DMG is still built on MacMini5. | `.github/workflows/build-windows.yml` |

## Pianoroll desktop (`pianoroll/`)

| Term | Meaning | Where / details |
|---|---|---|
| **PianoDesk** | The standalone Electron app Pianoroll (1.0.0): a self-contained port of GoNetLogo's PianorollV2 model, with no GoNetLogo server, no NetLogo engine and no network. Falling-note roll, pedal strip, the 297-song library, tempo/volume/look-ahead, reverb, vibrato, instrument and per-track overrides, plus File > Open, drag and drop, a seek bar and a clickable keyboard. | `pianoroll/`, built as `dist/mac-arm64/Pianoroll.app` and `dist/Pianoroll-1.0.0-arm64.dmg` on MacMini5 |
| **RollPort** | The player logic ported procedure by procedure from `PianorollV2.nlogox` (go, play-due, play-one, refresh-roll, time-y, build-summary). It turns the song into the same sound events GoNetLogo's sound extension sends, scheduling 0.75 s ahead on the audio clock. | `pianoroll/src/engine.js` |
| **SmfPort** | The JavaScript port of GoNetLogo's Go MIDI parser (`pkg/nl/ext/midi/smf.go`) and the midi extension reporters: notes, note-programs, note-expression, controls, pedals, tracks, at. | `pianoroll/src/midi.js` |
| **VendorSound** | GoNetLogo's browser audio code (`frontend/src/sound.ts`, `soundfont.ts`) copied unchanged and bundled with esbuild, so playback sounds the same as on the site. | `pianoroll/src/vendor/`, `scripts/build-renderer.js` |
| **FluidBanks** | The FluidR3 General MIDI sample banks (129 `.gms` files, about 15 MB, MIT), downloaded once by `npm start` / `dist:mac` into `assets/soundfont/v1` and bundled in the app, never committed. Without them the oscillator synth plays. | `pianoroll/scripts/fetch-soundfont.js` |
| **AppScheme** | The private `app://pianoroll/` scheme the window loads from, so `fetch()` can read the bundled MIDI files and sample banks offline. | `pianoroll/main.js` |
| **PrSmoke** | `npm run test:smoke` (or `test:smoke:app` for the built .app): launches the app, plays 3 s of the first library song and checks that it ran with no errors, drew bars and decoded a sample. | `pianoroll/scripts/smoke.js` |

## AUCC auctions (razrman/aucc-systems)

| Term | Meaning | Where / details |
|---|---|---|
| **Record-only chain** | AUCC's Solana design where the chain is a public record only: bids and sales are stored with US-cent amounts, the payment rail and a hold reference hash, plus the draw commitment, reveal and result. No AUCC token and no money on-chain; dollars move only on the payment rails. | docs/RECORD_ONLY_CHAIN.md, programs/aucc_auction/ |
| **PaymentRail** | Backend trait for payment processors: authorize (hold), capture, release (void), refund, payout, reauthorize. Implemented by StripeRail (stripe_sim) and XPayRail (xpay_sim, modeled on the X Pay merchant API); RealXPay is a disabled stub; PayPal is backlog. | backend/src/payment_rails.rs |
| **Hold ref hash** | SHA-256 of "<rail>:<payment hold id>", stored on-chain with each bid so anyone can confirm a hold existed without seeing the processor's id. | payment_holds table (migration 018) |
| **Hold reauthorization** | Policy for auctions longer than a rail's hold window (Stripe about 7 days, X Pay 14 days): a background task replaces a hold nearing expiry with a fresh one instead of limiting auction length. | refresh_expiring_holds |
| **WithdrawBid / CancelAuction** | Program instructions the platform uses to record a banned buyer's bid withdrawal or a banned seller's auction cancellation on-chain. If the draw lands on a withdrawn bid, the next eligible bidder is promoted. | programs/aucc_auction/src/processor.rs |
| **Verify on Solana** | Button and modal on each bid view showing bid records, explorer links, the commitment, the revealed seed and the recomputed winner. Data from GET /api/listings/{pda}/verify. Explorer cluster comes from SOLANA_CLUSTER (localnet, devnet, mainnet). | web/app.js |
| **Devnet dev** | AUCC dev on Solana devnet instead of a local validator (branch feat/dev-devnet). Uses dev's own devnet program Cvb5W1uK...; the POC on the Mac mini stays on localnet. | aucc-systems config/dev.env, docs/RECORD_ONLY_CHAIN.md |
| **Helius drop-in** | If SSM /aucc/dev/HELIUS_API_KEY exists, the server builds the Helius devnet RPC URL from it; otherwise it uses the public devnet RPC. The key is redacted in logs. | backend/src/lib.rs resolve_solana_rpc_url |
| **PDA remap** | Startup step that re-derives listing PDAs when the program id changes (listing PDAs depend on the program id), renaming listings and all listing_pda references in one transaction. | backend/src/catalog.rs remap_listing_pdas_for_program |
| **Devnet deployer** | Upgrade authority and fee payer for dev's devnet program, 5sDFKmJa.... Its keypair is in SSM /aucc/dev/SOLANA_DEVNET_DEPLOYER_KEYPAIR. | scripts/deploy-devnet-program.sh |

## Machines

| Term | Meaning | Where / details |
|---|---|---|
| **MacMini5** | Mac mini M5 Pro, 64 GB, dedicated to AI coding. All coding, building, testing, screenshots and clips happen here. | |
| **MiniMe** | Windows 11 PC running Jan.ai. | |
| **CRNNCUC** | Windows PC DESKTOP-CRNNCUC, the one John often chats from. | |
| **OldMac4** | Old Mac mini M4, 16 GB, being traded in. | |
