# HiFi-Decode port (FM audio RF capture → audio file) - Prompt Log

**Started:** 2026-12-25 13:42
**User request:** "Port vhs-decode's HiFi-Decode to Tape Decode Rust"
**Branch:** `feat/hifi-decode`, six commits on `feat/cvbs-decode` dbb5c58 and five
of a second round, see "Second round" (not pushed)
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

## Second round: expander order and Betamax HiFi (2026-12-25)

**User request:** "3 check the test repository if not the community
repositories, you can also use one of the ali tapes on the decode station,
there is a ton of sample data from current working projects to use, tap
U-Search database to see across all the drives. Keep it local for now until
all formats have tested working, also from MISRC GUI, add Betamax support for
HiFi"

**Commits** (on 2f42717, not pushed): 26fadcd expander before the mix,
c34e86b Betamax HiFi, f4fbb5e launcher, f585176 docs, then this log.

### Samples (found with USearch across the drives)

- `Ali_Video8` tapes: all mono.
- `Gary_8mm` Hi8 PAL `Tape_01` to `Tape_04` on the Decode PC's 18 TB drive:
  stereo, each captured with the deck's own audio output
  (`*_baseband_stereo_ch1_ch2_aligned.flac`), which serves as the reference.
- Betamax HiFi: only in the community Google shared drive
  (`000 Betamax Samples`). demento's SuperBeta HiFi capture (298 MB) was
  copied to `~/hifi-test-samples/betamax/` on the Decode PC. The larger ones
  (TVTA SuperBeta HiFi 0.9 to 3.8 GB, rivvit NTSC Beta HiFi 1.0 to 1.5 GB)
  were not: they pass through the workstation's Drive cache.

### Expander order (Video8 and Hi8)

Answers the open item under "Not verified". Two 60 s excerpts, decoded with
the expander after the sum/difference matrix (first-round build) and before
it, against the deck's audio. The deck's audio correlates only about 0.3
with any decode sample for sample, so the measures are of level, 200 Hz to
6 kHz in 50 ms frames, over the loudest 70 % of frames.

| Tape, excerpt | Order | L−R balance error | Level slope L / R | Side/mid (deck) |
|---|---|---|---|---|
| Tape_03, 600 s (16-bit) | matrix, then expand | 2.33 dB | | |
| | expand, then matrix | 0.27 dB | 0.989 / 0.972 | −6.0 dB (−6.8) |
| | Python hifi-decode | 0.91 dB | 1.061 / 1.014 | −9.5 dB (−6.8) |
| Tape_01, 300 s (8-bit) | matrix, then expand | 2.23 dB | 1.465 / 1.243 | −5.1 dB (−9.6) |
| | expand, then matrix | 0.30 dB | 1.018 / 0.892 | −9.3 dB (−9.6) |
| | Python hifi-decode | 1.17 dB | 1.344 / 1.087 | −10.4 dB (−9.6) |

- Each carrier is now expanded before the mix, for every system; the mix
  moved from the `Finisher` to the end of the `PostProcessor`.
- Video8's make-up gain went from 6 to 0 dB. The mono Video8 capture keeps
  its level: −23.70 dBFS before, −23.68 dBFS now, mono on both channels.
- VHS: the fixture decodes byte for byte as in the first round in stereo,
  left, right, at 44.1 and 192 kHz, with RMS detection, normalize, auto fine
  tune and with every stage off, and so does Tape 22 with the defaults.
  `sum` and `mid-side` changed on purpose.
- `flac --skip` refuses the Tape_01 capture, whose header has no sample
  count; the excerpt was cut by decoding from the start.

### Betamax HiFi

- NTSC Beta and SuperBeta HiFi: four carriers at 87.75, 97.25, 106.75 and
  116.25 times the line frequency (1.3807, 1.5302, 1.6796, 1.8291 MHz), left
  and right of the first head, left and right of the second. Profile
  `NTSC_BETAMAX_HIFI` (`fm_audio_channels.system` `beta_hifi`), also for a
  SuperBeta HiFi tape. PAL Betamax HiFi uses heads of its own and is not
  decoded.
- `demodulate` gives both heads' audio of each channel and both carriers'
  power on the 192 kHz grid. `hifi/heads.rs` joins them: the head on the tape
  is the one whose carriers stand above the other's crosstalk, against a
  threshold half way between the low and high tenths of the power ratio
  around each 25 ms cell. The cells sit on a grid fixed to the stream, so the
  join does not depend on the block cut (unit test; 1 and 36 threads give the
  same file).
- On the test capture the head's own carriers are at −32 dB and the other
  head's crosstalk at −42 to −43 dB. The disturbance at a switch spans four
  192 kHz samples; its pulse area is 0.95 full-scale samples in the median.
- Head-switch repair. The Beta playback equaliser turns any error at the
  switch into a 0.3 ms pulse, so the interpolators were compared on the real
  joined audio by bridging the middle of each field, where the true audio is
  known. Level of the resulting pulse train after the equaliser (programme:
  −25.1 dBFS):

  | Repair | Pulse train |
  |---|---|
  | none (the real switches) | −57.6 dBFS |
  | straight line, 6 samples | −63.6 dBFS |
  | straight line, 14 samples (73 µs) | −50.7 dBFS |
  | least-squares cubic, 6 samples | −62.3 to −66.9 dBFS |
  | prediction from the audio's autocorrelation, 6 samples | −72.1 dBFS |

  The last is used: 32 neighbours either side, autocorrelation of 2048
  samples either side. The VHS head-switch remover is not run on joined
  audio: on a synthetic capture it left an error of 0.064 against 0.032
  without it.
- Playback processing (`hifi/beta.rs`): equaliser, two line-frequency
  notches, the stereo-linked wide-band gain, treble shelf and top shelf in
  1 ms steps, and a 20 kHz low-pass, after `gui_beta_hifi.c` of MISRC GUI at
  edd17064. The filters are fixed to 48 kHz. `--no-deemphasis` skips the
  fixed filters, `--no-expander` the gains.
- Refused for Betamax HiFi: `--audio-rate` other than 48000,
  `--auto-fine-tune`, `--bias-guess`, `--left-carrier`, `--right-carrier`,
  and the options that tune the expander and the de-emphasis.
- The end report names the channels left and right. Carrier offsets come
  from the `Finisher` for every system (VHS reports are unchanged).

Test capture: `demento_SB-UltramanDynaTitle-BII_superbeta_HiFi_ntscj_cxadc_40msps.flac`
(8-bit, 40 MHz, 13.9 s), decoded with `--profile NTSC_BETAMAX_HIFI`:
666,266 frames, peak 37.34 %, carrier offsets +0.10 / +0.11 kHz, no
dropouts. FLAC 24-bit 48000 Hz 2 ch 13.881 s by ffprobe and MediaInfo;
`flac -t` passes. 19.3 s on 36 threads (0.7 times real time: four carriers),
160.7 s on one; 2.2 GB peak memory.

Reference: there is no Python decoder for Betamax HiFi. MISRC GUI's decoder
was run over the whole capture by a small harness (a 63-tap half-band filter
to 20 MHz, then `gui_beta_hifi_process`).

| Measure | Result |
|---|---|
| Level per octave band, 60 Hz to 12 kHz | within 0.4 dB of MISRC GUI |
| 12 to 20 kHz | 7 to 9 dB below MISRC GUI; coherence 0.11 to 0.18 |
| 50 ms frame level, difference | 0.33 dB standard deviation, slope 0.99 |
| Delay | 23 frames (0.48 ms, MISRC GUI later), steady within 0.1 frame |
| Null, 200 Hz to 6 kHz, whole file | −10.4 / −10.9 dB |
| Null by position in the field | −27 dB between the switches, −2 dB at them |

78 % of the difference's energy sits in 1 % of the samples, at the head
switches. There MISRC GUI's output has pulses of up to 0.65 that this decode
has not (peak 0.846 against 0.373); the joined audio of this decode holds
nothing of that size at those switches.

### Launcher

- A `beta_hifi` profile is refused at launch at another audio rate or with
  Measure carriers or Auto fine tune ticked. The layout check gained these
  cases ("OK: Betamax HiFi command"). Only tooltips and messages changed;
  the re-rendered screenshots are the same files.
- `decode.py --selftest` reads `beta_hifi` back from `NTSC_BETAMAX_HIFI`.

### Verification

- `cargo test --release --workspace`: 41 library and 15 CLI tests pass. New:
  the head join (fields, a weak head under crosstalk, independence of the
  cut, short runs, a bridged switch), the Beta playback (gain against level,
  line notch, switched off), a synthetic four-carrier capture end to end,
  the mix modes, and a left-only programme through sum and difference
  carriers.
- The first commit of the round was built and tested on its own (32 + 15
  tests).

### Not verified

- Betamax HiFi on more than this one capture: plain NTSC Beta HiFi and the
  longer SuperBeta HiFi captures are still to be copied.
- Heads whose carriers sit at different offsets would leave a 30 Hz step;
  this tape's two heads are both at +0.6e-3 of full scale. Not handled.
- The pulses in MISRC GUI's output were seen with the harness, not in the
  GUI.
- The launcher's hifi-decode tool on a real display.
- A stereo Video8 tape and NTSC Hi8 (both Hi8 references are PAL); NTSC VHS
  HiFi on a capture that is NTSC.

## Third round: HiFi-Decode window, larger Betamax captures (2026-12-25/26)

Asked for: test the larger Betamax HiFi captures, add a HiFi-Decode window
to the launcher that mirrors vhs-decode's HiFi-Decode GUI, and put the test
decodes where they can be listened to (Numbers-Server, share `Main`).

### CLI

Two options on `hifi-decode`, for a program that runs it:

- `--monitor`: also writes the audio to standard output as 16-bit WAV while
  it decodes. A reader that stops reading holds the decode. Needs an output
  file.
- `--stop-on-stdin-close`: ends the decode when standard input closes and
  finishes the files with the audio so far. Refused with the capture on
  standard input.

Checked: a decode without them is byte-identical to round two (PAL VHS
fixture, md5 d023663f...), the file written with `--monitor` is identical,
the monitored samples are those of the 16-bit WAV decode, and Tape 22
stopped after 1.5 s leaves a 3.00 s FLAC (`flac -t`, ffprobe, MediaInfo)
equal to the start of the full decode.

### HiFi-Decode window (`decode_hifi_gui.py`)

Laid out like the original (`HifiUi.py`, vhs-decode `vhs_decode` 15e480ac):
the same sections, labels, dials, transport buttons and plot. It opens from
the tool "tape-decode hifi-decode (HiFi-Decode window)" or File > Open
HiFi-Decode window, with the form's capture. The guided form stays.

- Runs `tape-decode hifi-decode` with `subprocess.Popen` and reader threads.
  Pause stops reading the monitor stream; Stop closes standard input and
  kills after 20 s.
- Preview through `PyQt6.QtMultimedia` (`QAudioSink`), not sounddevice:
  PyQt6 is bundled whole, so the bundles gain no dependency; sounddevice
  would add PortAudio and cffi to three builds and need `libportaudio2` on
  Linux. A distro PyQt6 has QtMultimedia as a package of its own; without
  it the window decodes and says why it cannot preview.
- Formats VHS, Video8/Hi8 and Betamax (the names of `FORMAT_LABELS`).
  Betamax is NTSC only, 48000 Hz, carriers, expander and de-emphasis greyed.
- Added to the original: Input Format, a status line (progress, speed), the
  decoder's log in the finished notice. Left out, the decoder having
  nothing for them: Hilbert demodulator choice, resampler quality, the
  expander's low-pass. The plot is QPainter, not matplotlib. Auto fine tune
  is off by default, as in the original's CLI.
- Bundles: `--hidden-import decode_hifi_gui` in the three build scripts; the
  self-test builds the window and, in a bundle, requires QtMultimedia.

`scripts/dev/check_hifi_window.py --capture <Tape 22>`: 18 checks pass. The
standards table equals `post.rs` and `request.rs`; nothing is cut off in any
format, folded or open; the commands are the expected ones; Play writes the
file the CLI writes (byte-identical); a paused decode holds its frame count
and file size for 2 s and resumes to the same file; Stop leaves a file that
passes `flac -t`; both previews play into a stand-in for the audio device.
`check_launcher_layout.py`: nothing moves with the new tool selected, and
the tool opens one window with the form's capture. `decode.py --selftest`:
`SELFTEST OK`.

### Betamax HiFi on seven captures

Copied from the shared drive (through the Drive cache) to the Decode PC:
rivvit BII samples 1 and 2 (16-bit, `.flac.ldf`, which is plain FLAC), TVTA
SuperBeta HiFi #1 to #5 (8-bit; #5 is BIII), 0.9 to 3.8 GB each.

- The TVTA FLAC headers say 20000 Hz, their names 40 Msps. At 20 MHz no
  carrier is found (0 % peak); at 40 MHz the carriers sit within 1.4 kHz.
  `--frequency 40` is needed; the launcher takes it from the name.
- All seven decode with carrier offsets of -1.40 to +0.86 kHz and dropouts
  of at most 0.05 %. Speed 0.7 to 1.2 times real time on 36 threads, 2.1 to
  3.0 GB peak memory.
- TVTA #5 clicked at about one head switch in four. Cause and fix are in
  commit 9aee3e9: the switches were misplaced by up to 60 samples. Runs of
  clipped samples 11/10 -> 1/1; demento unchanged to 0.01; the other BII
  captures unchanged in peak level and clipped runs.
- TVTA #2 peaks at 180 % of full scale and clips in 168 of 197 s; #4 and #5
  reach 112 %. It is the tapes' level: 20 s of #2 through MISRC GUI's
  decoder (`beta_ref`) has the same level within 0.09 dB per second (rms
  -12.60 against -12.54 dBFS); MISRC limits at 0.98 where this clips.
  `--normalize` decodes them without a clipped sample.
- `--gain` acts before the expander, on Betamax as on the others, so it
  changes the expansion with the level: `--gain 0.25` lowered #2 by about
  18 dB, not 12. Left as it is; reported.

Every decode: FLAC 24-bit 48 kHz 2 ch, `flac -t` ok, ffprobe and MediaInfo
agree on format and duration.

### Test decodes for listening

`/mnt/user/Main/HiFi-Decode test outputs/` on Numbers-Server
(`\\Numbers-Server\user\Main`): `1 VHS HiFi`, `2 Video8`, `3 Hi8 stereo`,
`4 Betamax HiFi`, 23 files, 305 MB, checksums verified after copying. The
three loud Beta tapes are there as decoded and normalized.

### Verification

- `cargo test --release --workspace`: 43 library and 15 CLI tests. New in
  the head join: a head shown briefly is outvoted, a switch found by the
  carriers of the head that leaves, a switch found by the ratio under a
  burst.
- 36 threads against 3 on 8 s of TVTA #5: identical.

### Not verified

- The preview on a real audio device, and the window on a real display, on
  Windows and on macOS: checked off-screen on Linux only.
- The bundles: none was built; the hidden import and the self-test step are
  untested in a PyInstaller build.
- What the bursts on the second head's carriers near the switches are.
- About 20 of 460 switches in 8 s of TVTA #5 still leave the tone around
  them (was 110); one clipped click remains in its 50 s.
- PAL Betamax HiFi; a Beta tape whose heads sit at different carrier
  offsets.

## Windows EXE built by hand for an end-user test (2026-12-26)

Asked for: a full EXE like the one an end user gets. Built on the Windows
workstation in `L:\tape-decode-exe-build` (agreed drive and path), with the
commands of `.github/workflows/build_windows_decode.yml`, x86_64 only: Rust
nightly, four decoder builds (v1 to v4), Python 3.12 venv, PyInstaller
6.22.3 with PyQt6 6.11.0 and PyQt6-Qt6 6.11.2 (`requirements-launcher.txt`), the bundle self-test with
foreign Qt DLLs beside the EXE, the icon check. No workflow was run and
nothing was pushed.

Result: `decode-rust-gui-windows_4.4.1-26-ga07f1ed_x86_64.exe`, 101.9 MB,
sha256 637E8D1F...B760759B, not signed. `SELFTEST OK`, `WINDOWS_ICON_OK`.

Found on the way:

- The self-test failed with the foreign Qt DLLs present and passed without
  them: `DLL load failed while importing QtMultimedia`. With a `Qt6Core.dll`
  beside the executable PyQt6 names that folder as Qt's, and Python loads
  extension modules without PATH, so only the three preloaded libraries
  were found. Fixed in `decode_runtime.py` (a07f1ed): the bundled `Qt6\bin`
  is a DLL directory of the process and `Qt6Network`, `Qt6Multimedia` are
  preloaded too. The self-test and the window now say why QtMultimedia did
  not load.
- A UPX on PATH (here MSYS2's) is picked up by PyInstaller: 91.7 MB against
  101.9 MB, with one packing error in the log. The EXE was built without it.
  The build script does not pass `--noupx`.

Checked on Windows before the build folder was deleted:

- The v3 and v1 decoders write files byte-identical to the Linux build's
  for the PAL VHS fixture, NTSC VHS Tape 22 and the demento SuperBeta
  capture (`flac -t` ok; ffprobe: FLAC 48000 Hz, 2 ch, 24 bit). The v4 build
  does not start on this CPU (Ryzen 9 5950X, no AVX-512), as expected.
- `check_hifi_window.py --capture <Tape 22>` from source with the bundle's
  PyQt6 wheels and the v3 decoder, on the `windows` platform plugin with the
  window kept off the screen: 18 OK, 0 FAIL (Play byte-identical to the
  CLI, Pause holds, Stop leaves a `flac -t` clean file, both previews into
  the stand-in output). Two faults of the check itself were fixed: a path
  expectation with `/`, and printing `β` to a cp1252 console.
- On the `offscreen` platform on Windows the "nothing is cut off" check
  fails (a fixed-pitch fallback font); on the `windows` platform it passes.
- `QAudioSink` opens the default output of this PC at 44100 and 48000 Hz
  and plays silence without error.

Not verified: the EXE's window on screen and audible preview (the user's
test); arm64; an installed copy started from a path with spaces or by
double click.

## Fourth round: previews, window clean-up, Decode HiFi tab (2026-12-26)

Asked for after the EXE test ("works fine"): the three preview modes fixed
(Preview only and Preview real-time locked to real time, Preview with decode
working), the window's UI cleaned up, and for Hi8/Video8 and NTSC Betamax a
"Decode HiFi" checkbox that adds a HiFi decoder tab, decoding in sync by
default and separately by choice. Answers to the questions asked back:

- Previews: hold real-time and preview-only to 1x and play every sample;
  with-decode writes the file at full speed; buffer the decode so playing
  has no dropouts.
- Clean-up: "The text selection boxes are unneeded, input format is not
  needed as it should be automatic".
- Decode HiFi: a tab in the launcher, started together with the video.
- EXE: rebuild in `L:\tape-decode-exe-build`, folder kept until confirmed.

### Previews (b23f0f1)

The window let the decoder run at full speed and played half a second of
every few seconds. Each mode now plays all of the audio at 1x through a
`PreviewSpool`:

- Preview real-time, Preview only: the spool is in memory, the decoder is
  held (its pipe not read) once 30 s wait.
- Preview with decode: the decoder is never held; the spool is a temporary
  file beside the output file (`hifi_preview_*.tmp`, deleted on close), and
  playing goes on after the file is finished.
- Playing starts with 1 s waiting and, after running dry, with 5 s.

### Window (b23f0f1)

- Input Format control removed: FLAC by the `fLaC` magic, else the
  extension (`.r8`, `.r16` added to `decode_detect`), else `u8`.
- "Text selection boxes" was read as the full-width framed boxes behind the
  checkbox labels; they are removed in the stylesheet. This reading is the
  assistant's and is put to the user with a screenshot.
- `HifiDecodeWindow(embedded=True)`: the window as a panel (no input file
  row, sections in a scroll area).

### Decode HiFi tab (afd08af, 311d880)

- `decode_hifi_check` beside the detect checkbox, enabled for the decode
  tool with a Video8 or Hi8 profile or any NTSC Betamax or SuperBeta
  profile. The first version went by the profile's own FM audio system and
  left SuperBeta captures (detected as `NTSC_SUPERBETA`) and plain
  `NTSC_BETAMAX` without the offer; found with the demento SuperBeta
  capture on Windows, fixed in 311d880.
- A `QTabBar` over a `QStackedWidget`: a `QTabWidget` made the form 4 px
  larger in both directions for every user, the bar and stack leave it at
  974 x 507.
- Launch starts the panel's decode, then the video terminal; neither when
  the audio decode does not start. "Decode with the video" unticked: the
  tab runs by its own buttons.

### Verification

Decode PC (Linux, offscreen):

- `check_hifi_window.py --capture <Tape 22>`: 26 OK, 0 FAIL. Each preview
  mode hands the stand-in output the 16-bit audio of a decode at the
  preview rate sample for sample; the held modes hold the decoder; with
  decode finishes the file ahead of the playback; no spool file is left.
- `check_launcher_layout.py`: nothing moved; the offer, the tab, the
  launch. With `--capture`: the Video8 1 min capture decoded in the tab is
  byte-identical to the CLI's file (NTSC_VIDEO8, 6266008 bytes), as is the
  demento SuperBeta capture (NTSC_BETAMAX_HIFI, 3079351 bytes).
- `decode.py --selftest`: SELFTEST OK.

Windows (source of the build clone at 311d880, the bundle's wheels, v3
decoder, `windows` platform plugin, windows not shown):

- `check_hifi_window.py --capture <Tape 22>`: 25 OK, 0 FAIL.
- `check_launcher_layout.py --capture <demento SuperBeta>`: all OK, the
  tab's file byte-identical to the CLI's (3079351 bytes).

EXE: `decode-rust-gui-windows_4.4.1-32-g311d880_x86_64.exe`, 106890004
bytes, sha256 B75EE717...218855FA, not signed, `SELFTEST OK`,
`WINDOWS_ICON_OK`. The decoder builds were reused from the build of afd08af
(no Rust change since).

### Not verified

- Sound: every preview check plays into a stand-in output. Whether the
  three modes sound right, without gaps, on a real device is the user's
  test.
- The tab and the cleaned-up window on a real display.
- Decode HiFi started together with a real video decode in a terminal (the
  check replaces the terminal); the two decodes sharing the CPU.
- A Hi8 capture (Video8 and SuperBeta were decoded in the tab), and a
  Betamax capture slower than real time in a held preview.

## Fifth round: notice buttons, transport marks, merge into master (2026-12-26/27)

Reported with a screenshot of the overwrite question: "yes/no etc are not
clean, also not hearing anything now", then "Play/Pause are also not scaled
properly", then "after Icon and sub-window fixups, lets merge this into
main".

### Fixes (bc744ec)

- Notices: the window's style sheet gives `QPushButton` a border and no
  padding, so Yes/No and OK were as small as their text (measured after the
  fix on Windows: 86 x 24 px). Buttons of a `QMessageBox` or `QInputDialog`
  have a minimum size and padding. The overwrite question names the file
  and its folder on a line each instead of wrapping the path.
- Play, Pause and Stop: the characters "▶", "||" and "■" are drawn by Segoe
  UI at three sizes. They are drawn icons of one size.

### "Not hearing anything"

- The EXE running at the time of the report was the earlier build
  (4.4.1-26-ga07f1ed, started 05:13:13); the new build's file had not been
  read since it was built. The report is of the earlier build; which button
  was pressed is not known (Play plays nothing).
- `AudioOutput` is the same code in both builds. From source on Windows with
  the real `QAudioSink` on the PC's default output (VB-Main, Voicemeeter):
  the sink is active, without error, and takes 176400 bytes a second. A
  440 Hz tone of amplitude 0.05 fed through `AudioOutput` holds the
  endpoint's peak meter (IAudioMeterInformation) at 0.050 for its 3 s. (A
  first test with a Preview only of Tape 22 showed two spikes and was read
  as audio; Tape 22 is near silent but for pops at 2 s and 6 s, so it
  showed nothing.)
- Sound from a real output device: confirmed by the user on the EXE of
  62db462 ("Sound confirmed on real hardware"), after first hearing nothing
  in the preview modes; the PC's default output is Voicemeeter's virtual
  VB-Main.

### Transport row (a03af4a)

Reported on the EXE of 62db462: icons and notices fixed, the icons "a bit
shifted lack of spacing"; asked back, the Preview/Play/Pause/Stop row is
too tight to the box above (2 px; the marks measure centred in the
screenshot). The row has 8 px above it (`TRANSPORT_GAP`).
`check_hifi_window.py`: 28 OK, 0 FAIL on Linux and on Windows.

### Merge

`feat/hifi-decode` (25 commits, to bc744ec) merged into master (51f96bc,
ten commits of CVBS and tape sync since the branch's base) with a merge
commit; no conflicts. On the merged tree, Decode PC:

- `cargo build --release` without warnings; `cargo test --release`: 58
  passed, 0 failed.
- `decode.py --selftest`: SELFTEST OK.
- `check_hifi_window.py --capture <Tape 22>`: 27 OK, 0 FAIL.
- `check_launcher_layout.py --capture <Video8 1 min>`: 10 OK, 0 FAIL, the
  tab's file byte-identical to the CLI's (6266008 bytes).
- `hifi-decode` of the PAL VHS fixture, Tape 22 and the demento SuperBeta
  capture: byte-identical to the files the branch wrote before the merge
  (958793, 3546616, 3079351 bytes).

Not verified: the fixes and the previews by eye and ear on the EXE; a video
decode compared before and after the merge (the merge changes no file of
the video decode that master changed).

## Sixth round: the Preview button, Preview real-time at the decoder's speed (2026-12-27/28)

Reported on the EXE of a03af4a with the user's capture
`Tomas_test_PAL_SP_quick_2026.04.23_14.51.09_hifi_rf_8-bit_10msps.flac`:
"No sound output on preview modes", then "Nothing on any modes just decodes
to the end and nothing".

### Cause: ▶ was pressed, not Preview

- The bundle holds `plugins\multimedia` (ffmpeg, windows) and the FFmpeg
  DLLs. The window run from source on a copy of the bundle (its PyQt6, Qt
  and decoder, `sys.frozen` set), Preview real-time of the user's capture:
  the VB-Main endpoint meter read 0.3 to 0.46 for 12 s, and the user heard
  it.
- The EXE's audio session (IAudioSessionManager2) on VB-Main: volume 1, not
  muted, seven blips of about 0.5 s (the notice boxes' sounds). The decoder
  it started had `--audio-rate 48000`: a Play. A preview decodes at 44100.
- With the Preview button: sustained audio in the EXE's session (308 of 318
  samples at a peak of 0.05 or more). The user: "it works". Preview Mode
  applies to the Preview button only, as in vhs-decode; the README now says
  that ▶ decodes without playing.

### Preview real-time at the decoder's speed (e3a3686)

Asked for: "real-time should playback at a linear 1-10x speed rounded to
the nearest clean speed up % based off the speed of the decoder". Answers:
the pitch rises with the speed; steps 1, 1.25, 1.5, 2, 2.5, 3, 4, 5, 6, 8,
10x; follow the decoder, rounded down; Preview real-time only.

- The decoder runs at full speed; the audio waits in a temporary file
  beside the output file. `SpeedUp` plays a speed p/q by putting out q
  frames for every p, each the mean of the frames it stands for.
- The decoder's speed is measured from the arrivals of its audio over
  10 s. A first version measured over 4 s up to the current time: with one
  decoder thread (0.8x) it flapped between 1x and 1.25x six times, the
  decoder sending audio in bursts of seconds.
- A faster step is taken once the decoder is 5 % faster and 3 s of playing
  at it wait; a slower one as soon as the decoder is slower or less than
  1 s of playing waits.

Checks: `check_hifi_window.py --capture <Tape 22>` 30 OK, 0 FAIL on Linux
(1 → 1.5 → 2 → 2.5x, decoder 2.8x, four threads) and on Windows (1 → 3 →
4x, decoder 4.5x); every chunk replayed through a fresh `SpeedUp` at the
recorded speeds equals what was played. `check_launcher_layout.py` all OK;
SELFTEST OK.

### Confirmed and pushed

The user on the EXE of e3a3686: "All is good push". Restore point
`restorepoints/RESTOREPOINT_HIFI_DECODE_MERGED_20261228.{md,zip}`; master
pushed to GitHub (no workflow runs on a branch push).

Not verified: the Decode HiFi tab started together with a real video
decode in a terminal; Betamax HiFi decodes by ear.