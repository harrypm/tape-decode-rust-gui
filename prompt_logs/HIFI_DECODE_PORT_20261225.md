# HiFi-Decode port (FM audio RF capture → audio file) - Prompt Log

**Started:** 2026-12-25 13:42
**User request:** "Port vhs-decode's HiFi-Decode to Tape Decode Rust"
**Branch:** `feat/hifi-decode`, six commits on `feat/cvbs-decode` dbb5c58 (not pushed)
**Reference:** vhs-decode upstream 15e480ac `vhsdecode/hifi/`; Python
`hifi-decode` (`~/.local/bin`, Python 3.11) on the Decode PC.

## Pre-work state

- The Windows clone was checked out on `feat/cvbs-decode` and in use by
  another session, so it was not touched. The work was done in
  `~/tape-decode-rust-hifi` on the Decode PC (Linux Mint, i9-7980XE), a clone
  holding the CVBS branch, and nothing was built on the workstation.
- The branch started on the CVBS tip of the time (f443a37). That branch was
  rewritten while this one was in progress; the four code commits were moved
  with `git rebase --onto dbb5c58 f443a37`. One conflict, in the launcher's
  form, which had gained stacked option places: the HiFi tool was applied
  again on the new form (see "Launcher"). The pre-rebase commits are kept on
  the Decode PC clone as `backup/hifi-pre-rebase`.

## What was added

- Profile field `fm_audio_channels.system` (`vhs_hifi` for VHS and S-VHS,
  `video8_afm` for Video8 and Hi8; absent for Betamax HiFi, which is not
  decoded). Params-file name `fm_audio_system`.
- Library module `tape_decode::hifi`: `HifiSpec` (the filters of a request;
  `demodulate` turns one half-second RF block into the two carriers' audio at
  192 kHz on any thread), `Finisher` (joins the blocks in stream order:
  dropout compensation, head-switch interpolation, output rate, channel mix,
  gain) and `PostProcessor` (de-emphasis, expander, spectral noise
  reduction).
- Signal path: zero-phase Chebyshev II band-pass per carrier (order 22, f32
  sections) at the input rate → zero-crossing counter → order-8 CIC in
  integers → Kaiser polyphase to 192 kHz → polyphase to the output rate.
- Command `tape-decode hifi-decode --profile <NAME> <INFILE> <OUTFILE>`:
  24-bit FLAC, or 16-bit WAV for a `.wav` name or standard output (RF64 past
  4 GB); the FLAC and WAV writers are the crate's own. It takes the profiles,
  `--params-file`, the input formats and `--frequency` of `decode`. Full
  option list: `tape-decode hifi-decode --help`, copied into the README.
- End-of-decode report: peak level, share of the capture with dropouts per
  carrier, a warning for a carrier missing from half the capture or more,
  and the offsets of the carriers present.
- Launcher: tool "tape-decode hifi-decode (guided)", see "Launcher".

Not ported: the preview and the GUI, the GNU Radio output, the Hilbert
demodulator, the 10 and 12-bit raw overrides, the resampler quality, the
expander's unused low-pass options.

## Differences from Python hifi-decode

- The audio starts at the capture's first sample and has
  `round(samples × rate / input rate)` frames. Python's output leads with
  132 frames of padding at 48 kHz (measured: 131.998).
- No DC is subtracted per block; the post-processing removes it once.
- Dropouts: found on a window grid fixed to the stream. A lost span takes its
  level from the sound audio either side of the whole span; spans up to 4096
  samples bridge the level before to the level after, longer ones ease to
  none over 2048 samples. A muted span keeps the level through its fades.
  The result does not depend on where the blocks are cut (unit test).
- Video8 and Hi8 carriers (sum and difference) are never filled from each
  other: a lost difference carrier leaves mono on both channels. Python
  copies the sum into the lost difference carrier, which gives left-only
  audio at twice the level.
- Head-switch smoothing window is symmetric.
- Spectral noise reduction output is at its true position.
- Automatic fine tuning measures a block and decodes it again, with no state
  carried from the block before.
- `--bias-guess` decodes around the carriers it measures.
- 44.1 kHz output is converted by the exact ratio.
- The Video8 expander is primed on a copy of its side chain.
- Float to PCM conversion clips at full scale.

## Tests (Decode PC, hard data)

All figures are from the build of the committed tree
(`RUSTFLAGS="-C target-cpu=native"`).

- `cargo test --release --workspace`: 45 passed (30 library, 15 CLI), no
  warnings. Each of the code commits passes `cargo check` on its own.
- `decode.py --selftest`: `SELFTEST OK`. `scripts/dev/check_launcher_layout.py`:
  nothing moved in any step, "OK: hifi-decode command", "OK: HiFi options
  hidden for decode".

### A/B against Python on its fixture

`VHS_PAL_HiFi_FM_RF_8-bit_10msps_5sec.flac` (FLAC, mono, 8-bit, 10 MHz,
50,000,000 samples). Python's output is shifted by its lead and the two are
subtracted at the best gain; "null" is the residual against the signal.

| Rust options (Python: the same settings) | Gain difference, dB | Null ch 1 / ch 2, dB |
|---|---|---|
| defaults | +0.002 / −0.003 | −34.6 / −38.5 |
| every stage off (the demodulated audio) | 0.000 / 0.000 | −39.8 / −45.8 |
| head-switch interpolation only | 0.000 / −0.001 | −37.0 / −37.2 |
| de-emphasis only | +0.002 / 0.000 | −31.2 / −37.4 |
| `--no-expander` | +0.002 / −0.002 | −30.9 / −35.5 |
| `--no-head-switch-interpolation` | +0.002 / −0.001 | −35.0 / −40.9 |
| the same with `--dropout-compensation off` | +0.002 / −0.001 | −35.0 / −40.9 |
| … `--audio-rate 96000` | +0.001 / 0.000 | −35.0 / −40.9 |
| … `--audio-rate 192000` | −0.020 / −0.019 | −33.4 / −36.6 |
| … `--audio-rate 44100` | −0.022 / −0.021 | −22.7 / −23.2 |
| … `--audio-mode left` | +0.002 | −35.0 |
| … `--audio-mode right` | −0.001 | −40.9 |
| … `--audio-mode sum` | 0.000 | −42.5 |
| … `--audio-mode mid-side`, ch 1 | 0.000 | −42.5 |
| … `--audio-mode dual-mono` (two files) | +0.002 / −0.001 | −35.0 / −40.9 |
| … `--expander-detection rms` | +0.001 / 0.000 | −34.9 / −40.8 |
| … `--normalize` | +0.001 / −0.001 | −35.0 / −40.9 |
| … `--auto-fine-tune` | +0.002 / −0.001 | −34.8 / −39.6 |
| `--bias-guess` | +0.003 / −0.003 | −34.4 / −38.5 |

- "…" rows were decoded with `--no-head-switch-interpolation` on both sides.
- The 44.1 kHz figure is Python's: its 44.1 kHz decode does not match its own
  48 kHz decode resampled, where every other rate does.
- Mid-side ch 2 is the difference of two carriers holding the same tone, at
  −87 dBFS in both decoders: nothing to null.
- Spectral noise reduction cannot be nulled sample for sample, since Python's
  output delay moves from 224 to 200 samples over the first 1.4 s. Levels
  instead: `--spectral-nr 0.6` and `1.0` on the demodulated audio alone have
  the RMS within 0.01 and 0.04 dB of Python's and the peak within 0.01 dB;
  `--spectral-nr 0.6` on the full chain has the RMS within 0.02 dB and a peak
  1.4 dB lower (0.227 against 0.267), not looked into.
- Four further pairs from the same run, whose flags were not recorded: with
  `--gain` −34.4 / −40.5 dB, with changed expander constants −33.1 / −38.2 dB,
  and two with spectral noise reduction, RMS within 0.08 and 0.26 dB.
- The outputs of every row above and of the three spectral noise reduction
  cases were made again by the final build and are byte-identical to the
  ones first compared.

### Determinism and containers

- 1 thread and 36 threads: byte-identical output (fixture). 3 and 36 threads:
  byte-identical on the dropout-heavy capture below.
- x86-64-v3 build: byte-identical to the native build and the same speed
  (5.5 s on the 40.9 s capture). A plain x86-64 (v1) build is also
  byte-identical but 10 to 60 times slower, since it has no FMA.
- Raw input on a pipe gives the same audio as the FLAC file.
- ffprobe / MediaInfo of the outputs: FLAC 24-bit 48000 Hz 2 ch 5.000 s;
  WAV PCM 16-bit 48000 Hz 2 ch 5.000 s; Video8 FLAC 24-bit 48000 Hz 2 ch
  60.031 s. `flac -t` passes; ffmpeg decodes the 40.9 s output without error.

### Real captures

| Capture | Profile | Result |
|---|---|---|
| `VHS_NTSC_SP_Tape_22_…_hifi_rf_8-bit_10msps.flac` | `PAL_VHS` | Carriers measured at 1.4023 / 1.7986 MHz: PAL, whatever the name says. First carrier missing from 90.3 % of the capture, second with 7.56 % dropouts, offset −2.70 kHz. Peak 60.71 %. |
| the same | `NTSC_VHS` | First carrier missing from 99.7 %, second +89.78 kHz off: reported as a wrong profile or rate. |
| `Video8_NTSC_1min_testing_2025-05-14_08-15-53.flac` (40 MHz) | `NTSC_VIDEO8` | Mono recording: only the 1.4994 MHz carrier. Mono on both channels (L and R −23.70 dBFS, difference peak 8.8e-6), peak 31.29 %. Ch 1 nulls to −27.9 dB against Python, whose output is left-only and clips at 124 %. |
| `Hi8_PAL_SP_Tape_3_Run_2_…_video__hifi_rf_16-bit.flac` (40 MHz) | `PAL_HI8` | No FM audio carrier in the capture (−47 dBFS RMS): silence from both decoders; Rust reports both carriers missing. |
| `Testing_PAL_VHS_SP_…_hifi_rf_8-bit_20msps.flac` | `PAL_VHS` | Only a weak hump at 1.7996 MHz: silence from both decoders; Rust reports why. |

- The Tape 22 FLAC is cut off mid-frame (its header gives no length). Both
  decoders decode the 408,825,856 samples before the cut; Python prints a
  lost-sync error, Rust ends without a message.
- On Tape 22 the tape has silence and carrier loss from 2.9 to 6.0 s. Both
  decoders thump at the transitions; Rust's peak there is 0.586, Python's
  0.915.
- With every stage off, the 192 kHz demodulated audio of the real captures
  matches Python's band for band.
- No stereo Video8 or Hi8 capture was available.

### Speed (36 threads, native build)

| Capture | Audio | Rust | Python |
|---|---|---|---|
| VHS, 10 MHz 8-bit | 40.9 s | 5.4 s | 15.4 s |
| PAL VHS, 20 MHz 8-bit | 104 s | 50 s | 57.5 s |
| Video8, 40 MHz | 60 s | 53 to 55 s | 70.9 s |
| Hi8, 40 MHz 16-bit | 109 s | 47 s | 107 s |

- The FLAC input is decoded on one thread: `flac -d` alone takes 25.8 s on
  the 20 MHz file and 34.6 s on the Video8 one.
- From a raw file in RAM (400,000,000 u8 samples), 4 / 9 / 18 / 36 threads:
  14.3 / 6.8 / 4.3 / 4.4 s at 10 MHz, 14.2 / 7.5 / 4.8 / 4.0 s at 20 MHz,
  14.2 / 8.8 / 6.0 / 5.3 s at 40 MHz. Scaling flattens past about 18 threads,
  sooner at the higher rates, where a block is larger (80 MB of f32 per job
  at 40 MHz). Peak memory at 40 MHz and 36 threads: 3.1 GB. The cause was
  not measured (`perf` is not permitted on the machine).

## Launcher

- Tool "tape-decode hifi-decode (guided)". It shares the capture, profile,
  params JSON, frequency, input format, thread, overwrite and debug fields
  with the video decode.
- First version: four extra rows of "HiFi" options, disabled for the video
  decode. After the rebase the form had stacked option places for CVBS; the
  HiFi options became the last page of every place (`option_stacks`), so the
  form keeps its rows. Captions without flags (the tooltips name them) and a
  short minimum contents length on the HiFi dropdowns keep the minimum width
  at the video form's 874 px; the form is 11 px taller (516 against 505).
- Output: `<base>_audio.flac` or `.wav`. Threads 0 is passed as 1. Only
  options changed from their defaults are passed. A profile whose FM audio is
  not decodable is refused at launch.
- Screenshots re-rendered on the Decode PC as 4.4.1 by
  `scripts/dev/render_launcher_screenshots.py`, with a fourth,
  `docs/images/launcher-hifi-dark.png`.

## Faults found in the Python reference

- `--bias_guess` output is identical to the output without it.
- Spectral noise reduction: output delay moves from 224 to 200 samples.
- 44.1 kHz output does not match its own 48 kHz decode.
- A mono Video8 recording decodes left-only and clips.
- Dropout levels are measured over the lost span's noise, which thumps; mute
  fades leave out the level.
- A missing VHS carrier is detected in about 62 % of the windows with the
  reference thresholds (synthetic test).
- A FLAC that loses sync only prints an error.

## Not verified

- The launcher's hifi-decode tool on a real display (off-screen only), and
  the Windows / macOS builds.
- A stereo Video8 or Hi8 recording: the expander stays after the sum and
  difference matrix, as in the reference; whether the standard expands each
  carrier before the matrix could not be checked without one.
- A capture with both VHS carriers and real dropouts: the fill from the other
  channel is covered by unit tests and by Tape 22's second carrier only.
- NTSC VHS HiFi on a capture that really is NTSC.

## Possible follow-ups

- The zero-crossing counter places a crossing on the sample grid; placing it
  between samples would lower the demodulator's noise floor at low input
  rates.
- A message when a FLAC input ends mid-frame.
- Thread scaling past 18 threads at 40 MHz.
