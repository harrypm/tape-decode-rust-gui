# CVBS-Decode port (baseband composite capture → .tbc) - Prompt Log

**Started:** 2026-12-25 04:36
**User request:** "Port CVBS-Decode into Tape Decode Rust my GUI branch"
**Branch:** `feat/cvbs-decode`, from `origin/master` b2d1983 (not pushed)
**Reference:** vhs-decode `origin/vhs_decode` `cvbsdecode/{main,process}.py`,
`vhsdecode/format_defs/cvbs.py`; Python `cvbs-decode` g6680b763 on the Decode PC.

## Pre-work state

- The local clone's `master` was 51 ahead / 288 behind the force-updated
  `origin/master`. Old tip kept as `backup/local-master-pre-cvbs-20261225`;
  the work branch starts from `origin/master`.
- No cargo on the Windows workstation, and builds are not to be made there:
  built and tested on the Decode PC (Linux Mint, `~/tape-decode-rust-cvbs`,
  a `git clone --local` of `~/tape-decode-rust`), with the diff sent as a
  patch (`git diff origin/master --binary` → `git apply`).

## What was added

- Profile flag `decoder_params.baseband` (vhs-decode name `baseband` in
  `--params-file`). A baseband profile replaces the FM demodulator with an
  affine map of the samples onto the hertz scale the rest of the decoder
  works in; sync, TBC, levels and output are unchanged code.
- Format `CVBS` and profiles `NTSC_CVBS`, `PAL_CVBS`, `MPAL_CVBS`,
  `SECAM_CVBS`.
- Options: `--no-auto-sync`, `--clamp-agc`, `--agc-gain-factor`,
  `--agc-set-gain`, `--right-hand-hsync`.
- `decode_options.right_hsync` (CVBS: false) and
  `decode_options.level_adjust` (CVBS: 0, tape: 0.1); `--level-adjust` now
  defaults to the profile's.
- NTSC composite burst lock: every line is moved to bring its burst onto the
  4fsc grid, 33 degrees off the samples so that they fall on the I and Q
  axes, and the field's burst phase sets `fieldPhaseID`.
- Launcher: format "Composite Video (CVBS)", CVBS option controls, the FM
  recording options disabled and not passed for a baseband profile, file-name
  detection of `cvbs` / `composite`.

## Differences from Python cvbs-decode

- Levels: auto sync is per field (back porch + sync tip), with no state
  carried between fields, so `--agc-speed` is not ported. `--clamp-agc` is a
  per-line back-porch clamp (5-line median, interpolated) with a per-field
  gain. `--agc-set-gain` is the sync depth as a fraction of full scale.
- `--seek` is not ported (`--offset` exists).
- A zero-phase luma band-limit (supergauss, `video_lpf_freq` 12 / 14 MHz) is
  applied before the resample; Python applies none.
- NTSC burst lock follows the burst phase continuously across the field
  rather than snapping each line to the nearest half cycle.
- PAL `fieldPhaseID` stays the constant the tape profiles write.
- The sidecar's `medium` is `CVBS` for these profiles (`TAPE` otherwise);
  Python writes no `medium`.
- Dropout detection is off (no RF envelope); `--nldeemp` / `--subdeemp` are
  refused.

## Tests (Decode PC, hard data)

Inputs, per ffprobe + MediaInfo: all FLAC, mono, 16-bit.

| Capture | Rate | Samples |
|---|---|---|
| `cvbs-ntsc-hackdac-v2-misrc-v1.5.flac` | 40 MHz | 421,527,552 |
| `cvbs-pal-hackdac-v2-misrc-v1.5-test.flac` (first 10 s cut) | 40 MHz | 400,000,000 |
| `testing_capture_2026.05.11_15.13.46_cvbs_pal_rf_16-bit_17.9msps.flac` (first 20 s cut) | 17.9 MHz | 358,000,000 |

Results:

| Check | Rust | Python cvbs-decode |
|---|---|---|
| NTSC fields / size | 631, 910×263, file size exact | 630 |
| NTSC field order, faults, duplicates | alternating, 0, 0 | alternating |
| NTSC back porch code (nominal 15360) | 15337 | 16363 |
| NTSC burst p-p | 40.2 IRE | 40.1 IRE |
| NTSC active range | −15.6 … 106.7 IRE | −15.7 … 106.7 IRE |
| NTSC line burst phase spread within a field | 0.22° | 38.9° |
| NTSC `fieldPhaseID` | 1,2,3,4 from the burst | 1,2,3,4 |
| NTSC sync-tip noise (codes RMS) | 21 | 47 |
| PAL fields / size | 498, 1135×313, exact | 498 |
| PAL back porch code (nominal 16384) | 16288 | 17623 |
| PAL burst p-p | 43.9 IRE | 43.6 IRE |
| PAL active range | −27.1 … 104.9 IRE | −26.9 … 104.9 IRE |
| Sidecar black / white (NTSC) | 18048 / 51200 | 18048 / 51200 |
| Sidecar black / white (PAL) | 16384 / 54016 | 16384 / 54016 |
| Speed, PAL cut, 6 threads, busy machine | 22.9 fields/s | 3.6 fields/s (498 fields in 139.6 s) |

- Colour: `tbc-chroma-decoder` (ntsc2d / transform2d) pictures of the NTSC and
  PAL test cards match the Python decodes side by side; the 17.9 MHz
  camcorder capture decodes in colour (998 fields, no faults).
- Band-limit, Rust against Python spectrum of the active picture: NTSC flat
  to 5 MHz, −2 dB at 5.5–6 MHz, −10 dB at 6–6.5 MHz; PAL flat to 6 MHz,
  −2.3 dB at 6.5–7 MHz.
- `--mt-threads 6` output is byte-identical to the serial decode (`cmp`).
- `--clamp-agc`: back porch 15361 (min 15360, max 15362), sync tip 1025.
  `--agc-gain-factor 1.15`: 311.65 codes/IRE against 358.40 (ratio 1.150).
  `--agc-set-gain 0.1` and `--no-auto-sync` run; `--subdeemp` on a CVBS
  profile and `--clamp-agc` on a tape profile are refused with a message.
- Tape regression: `PAL_VHS` (519 fields) and `NTSC_VHS` (759 fields) decodes
  with the launcher's default flags are byte-identical in luma and chroma to
  the b2d1983 binary, and the sidecar fields are equal.
- `cargo test --release --workspace`: 11 passed. `decode.py --selftest`:
  `SELFTEST OK`. `scripts/dev/check_launcher_layout.py`: nothing moved
  (with two new CVBS steps). Launcher driven off-screen: a
  `..._cvbs_pal_..._17.9msps.flac` name selects `PAL_CVBS` at 17.9 MHz and
  the built command carries the CVBS flags and none of the FM ones.

## Second round: MISRC V2.5 HackDAC direct DC-coupled samples (2026-12-25)

User: "WE have local SECAM samples to test", then "adjust it so its color
accurate". Six 5 s captures (FLAC, mono, 12-bit, 40 MHz; the FLAC headers
give 200,344 samples at 40,000 Hz) copied to the Decode PC.

| Capture | Profile | Fields | Faults | Back porch (nominal) | Colour |
|---|---|---|---|---|---|
| `NTSC_SMPTE` | `NTSC_CVBS` | 298 | 0 | 15354 (15360) | correct after the fix below |
| `NTSC_Philips` | `NTSC_CVBS` | 298 | 0 | 15363 (15360) | correct after the fix below |
| `PAL_EBU` | `PAL_CVBS` | 248 | 0 | 16387 (16384) | correct (transform2d) |
| `PAL_Philips` | `PAL_CVBS` | 248 | 0 | 16386 (16384) | correct (transform2d) |
| `SECAM_HackTV_Bars` | `SECAM_CVBS` | 249 | 0 | 16351 (16384) | correct (`-f secam`) |
| `SECAM_Philips` | `SECAM_CVBS` | 249 | 0 | 16402 (16384) | correct (`-f secam`) |

NTSC hue fault found and fixed: the burst lock put the burst on the sample
grid (0 / 180 degrees), where the chroma decoder expects the samples on the
I and Q axes. On the SMPTE bars `tbc-chroma-decoder --chroma-phase` had to be
146 degrees for the least error against the nominal bar colours. With the
burst 33 degrees off the grid and the `fieldPhaseID` pairs exchanged the
least error is at 0 degrees, the same on frames 1-5, 50, 51, 100 and 148 and
with ntsc1d / ntsc2d / ntsc3d, and the old HackDAC NTSC test card matches
the user's own `cvbs-ntsc-hackdac-v2-misrc-v1.mkv`. The Python reference
build (g6680b763) shows the same hue fault on these captures, so the first
round's "matches Python" was not proof of correct NTSC colour.

Remaining RMS error on the bars is 0.068 of full scale and drops to 0.008
with `--chroma-gain 1.23`: the DC-coupled samples carry the burst and chroma
at 32.6 IRE p-p for a nominal 40 (PAL the same against 43), which is in the
captures, the older HackDAC capture measuring 40.2 IRE with the same decoder.

## Third round: launcher form, sidecar medium, PAL-M (2026-12-25)

- User ran the launcher on the Decode PC: "looks good", and asked for the
  form to change for CVBS. A baseband profile now shows Fixed levels,
  Right-hand hsync, Clamp + AGC and AGC gain factor in the places of IRE0
  adjust, sub-deemphasis, chroma track phase and FM audio notch (stacked
  widgets; the layout check reports nothing moved).
- "Fix the metadata so it says CVBS": the sidecar's `medium` is `CVBS` for a
  baseband profile. Checked: `SECAM_CVBS` → `medium=CVBS`, `PAL_VHS` →
  `medium=TAPE`.
- "generate some M-PAL samples with HackTV": three 5 s files made on the
  Decode PC in `~/Desktop/Quick-Tests/CVBS PAL-M HackTV synthetic/` with
  `hacktv -o - -t int16 -m 525pal -s 40500000 <input>` (colour bars, and
  ffmpeg lavfi `smptebars` and `testsrc2`), packed as FLAC with the rate in
  the header as 40500. 40.5 MHz is used because hacktv warns that 40 MHz
  gives this mode no whole number of samples per line. ffprobe / MediaInfo:
  FLAC, mono, 16-bit, 202,500,000 samples each.
- `MPAL_CVBS` decodes of the three: 297 fields each, alternating, no faults,
  back porch 15352-15370 (nominal 15360), burst 39.7-40.9 IRE; the
  `tbc-chroma-decoder` pictures show the bars in their right colours (judged
  by eye, not measured). These are synthetic signals, not hardware captures.

## Not verified

- `MPAL_CVBS` on a hardware capture.
- The launcher on a real display, and the Windows / macOS builds.
- The screenshots in `docs/images/` were re-rendered on the Decode PC with
  version `dev`; re-render with the release version when one is cut.
- The format's display name "Composite Video (CVBS)" is new and awaits the
  user's confirmation.
