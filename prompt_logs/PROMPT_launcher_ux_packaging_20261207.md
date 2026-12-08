# Prompt Log — Launcher options, AAA RF rate, packaging, update check, profile UX, auto MT
**Date:** 2026-12-07
**Repo:** /home/harry/tape-decode-rust (fork: harrypm/tape-decode-rust-gui)
**Branch:** master

## Requests (in order)
1. `--ire0-adjust` as a small dropdown, stock Back porch; fix RF-rate metadata
   for AAA (tbc-tools audio alignment); inspect packaging loose ends for
   self-contained use; add a Windows installer and a .deb; integrate an update
   check. Enable `--detect-chroma-track-phase` and `--fm-audio-notch` by stock.
2. FM notch: needs a config value with a reasonable base, as a dropdown.
3. Rebuild locally for inspection. Commit and push.
4. Bottom bar text overlapped (screenshot); add auto format detection from the
   file name (VHS / SP or LP / NTSC / PAL). Commit and push.
5. Split profile selection into System / Format / Speed.
6. Stop the UI shifting; auto MT distance size from system spec and core
   selection; hide profile JSON unless ticked; rename "tbc-tools / ld-analyse"
   to "Launch tbc-analyse"; File / Update menu bar instead of an update button.
7. Labels above the System / Format / Speed boxes to stop widening the UI.
   Update docs and dev docs.
8. "Just remove the labels": no captions on the profile selector at all.
9. Use β for the Betacam and Betamax formats: Format labels βmax, Super β,
   βcam (no Betacam profile exists yet); file-name detection reads β as Beta.
10. (2026-12-08) Commit and push to master and make a new release; add new
    screenshots and attach them to the release.
11. Remove the extra text at the bottom (the note under the terminal
    preview); commit, push and cut the release after the fix.

## Findings
- `rfSourceSampleRate` was already written in Hz and AAA reads it correctly;
  the gap was that the rate came only from `--frequency` (default 40). FLAC
  captures store the rate as kHz-as-Hz in STREAMINFO (40 MHz -> 40000).
- `--fm-audio-notch` bailed on formats without FM audio channels (U-matic,
  Betamax, ...), which made a stock-on notch unsafe.
- The bottom-bar overlap was the note label sharing the terminal preview's
  grid row after the option rows were shifted.
- Layout shift sources (measured by widget geometry across state changes):
  selector combos sizing to contents and the note label growing (70 widget
  moves over 7 state changes before, 0 after).
- The 11.7 GB `PAL_Hi8_2025-05-08_22-25-12.flac` STREAMINFO claims
  2,035,286,016 samples (51 s): a stale header count.

## Changes
### Committed and pushed (fork/master ca32097 -> 188cbd1)
- `4012943` fix(spec): skip the FM audio notch with a warning when the format
  has no FM audio channels.
- `97c4ae3` feat(cli): take the RF sample rate from the FLAC header when
  `--frequency` is absent (warn when they differ).
- `7626b81` feat(launcher): ire0-adjust and FM notch dropdowns (stock
  Back porch / Q 1), chroma track phase detection on, update check.
- `cf4f537` build: Windows installer (Inno Setup) and .deb packages, version
  stamping into `decode_version.py`, release uploads `*.deb` / `*_setup.exe`.
- `ad3da75` fix(launcher): note label on its own row below the preview.
- `188cbd1` feat(launcher): detect profile, input format and sample rate from
  the input file name (+ self-test check).

### Committed 2026-12-08 (fork/master 188cbd1 -> release v4.4.0)
One commit per change; intermediate file states were built and each stage
smoke-tested offscreen (profile list, detection, auto MT) before committing.
- `20bfb8a` fix(launcher): match rate tokens such as 28p6msps in file names.
- `a5921ba` feat(launcher): choose the profile by System / Format / Speed.
- `abccd4c` feat(launcher): keep the form still; show profile JSON only when
  ticked.
- `bc6ce33` feat(launcher): File / Update menu bar; "Launch tbc-analyse".
- `446d6a8` feat(launcher): size --mt-distance-size automatically.
- `72ed32e` feat(launcher): label the Beta family with β.
- `684c86f` docs(cli): FLAC header rate default and notch skip in --help.
- `006d692` ci: stamp the build version in the per-platform test workflows.
- docs: README, dev note, layout check script, rendered screenshots
  (`docs/images/`, `scripts/dev/render_launcher_screenshots.py`).
- This log.
- `c511d3f` feat(launcher): drop the note text under the form. Tool
  description -> Tool dropdown tooltip, detection result -> Detect checkbox
  tooltip, CVBS explanation already on the chroma checkbox; screenshots
  re-rendered. The first v4.4.0 run (on fef7346) was cancelled before any
  release existed and the tag was moved to c511d3f.

Release: tag `v4.4.0` (c511d3f) triggered `build.yml`: all six builds and the
release job passed (run 48006104513). Published with generated
notes and assets: zips, AppImages, DMGs, both `.deb`s and both Windows
`_setup.exe` installers (first CI run of the installer / deb steps). The three
screenshots are attached as `decode-rust-gui_4.4.0_*.png` and shown at the top
of the release notes.

### Contents of the round
- System / Format / Speed `ProfileSelector` (decode_detect owns the name
  split/join, labels, order, 525-line field rate); no captions, one row with
  the resolved profile name (min window width 1009 -> 841 px).
- No-shift layout: fixed-length combos, fixed-width profile name label,
  three-line note area, `QStackedWidget` swap of selector <-> profile JSON
  path (JSON controls hidden unless ticked); one-line composite note.
- File / Update menu bar (open input, choose output, open profile JSON,
  launch tbc-analyse, quit / version, check for updates, check at startup in
  QSettings, releases page); update button removed; "Launch tbc-analyse".
- Auto `--mt-distance-size` (Auto tick box, default on) from available memory,
  threads, sample rate, field rate and input length; tooltip shows the working.
  FLAC header sample counts that cannot fit the file size are ignored.
- File-name rate token fix: `28p6msps` was never matched (stem upper-cased
  before a lower-case `p` pattern).
- CLI help for `--frequency` and `--fm-audio-notch` describes the new
  behaviour; README help blocks regenerated from the binary (they were stale
  since the 20261105 rebase).
- README: installer/portable table, update check, launcher usage, packaging.
  Dev note `docs/DEV_NOTE_decode_launcher.md`; layout check
  `scripts/dev/check_launcher_layout.py`. Per-platform test workflows stamp
  the version too.

## MT memory measurements (PAL_HI8, 40 MHz, 36-thread host)
| threads | distance | peak RSS |
|---|---|---|
| 8 | 20 | 1437 MB (45 s) |
| 8 | 80 | 2244 MB (45 s) |
| 16 | 40 | 2629 MB (45 s) |
| 16 | 80 | 3715 MB (45 s), 4241 MB (180 s) |

Model: 0.8 GB + 50 MB x threads + 2.8 B x samples/field x threads x distance
(at or above every measurement). Auto = largest distance <= 120 within half of
available memory and >= 2 segments per thread; floor 10.

## Verification
- `cargo test -p tape-decode-cli`: 5 passed.
- Decode of `secam_quadruplex_etienne_colorbars_50f.flac` without
  `--frequency`: "RF sample rate 40 MHz taken from the FLAC header",
  sidecar `rfSourceSampleRate: 40000000.0`; notch skipped with a warning.
- `python3 decode_selftest.py` and bundled `dist/decode-rust-gui --selftest`:
  SELFTEST OK.
- `scripts/dev/check_launcher_layout.py`: nothing moved over 7 state changes.
- Local `.deb` built and inspected (`dpkg-deb -c` / `-f`).
- Not run: the CI workflow with the installer / .deb steps (Windows installer
  only builds on Windows; arm64 runner Inno Setup install via Chocolatey is
  the likeliest failure).

## Open items
- tbc-tools / tbc-analyse is not bundled in the packages; the launcher finds
  it on PATH or beside the executable only.
- Untracked repo-root clutter (old AppImages, zips, RESTOREPOINT_*).
- Logs copied to FUTO Notes AI Notebook.
