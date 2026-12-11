# Prompt Log — Launcher UX, auto MT, AAA RF rate, packaging, v4.3.0 re-cut
**Dates:** 2026-12-07 to 2026-12-08
**Repo:** /home/harry/tape-decode-rust (fork: harrypm/tape-decode-rust-gui), master

## Requests (in order)
1. `--ire0-adjust` dropdown (stock Back porch); fix the RF-rate metadata for
   AAA (tbc-tools audio alignment); packaging loose ends; Windows installer and
   .deb; update check; `--detect-chroma-track-phase` and `--fm-audio-notch` on
   by stock. FM notch Q as a dropdown with a reasonable base.
2. Rebuild locally; commit and push.
3. Fix the overlapping bottom text; detect VHS / SP or LP / NTSC / PAL from the
   file name. Commit and push.
4. Profile selection as System / Format / Speed.
5. Stop the UI shifting; auto MT distance size; profile JSON hidden unless
   ticked; "Launch tbc-analyse"; File / Update menu bar instead of a button.
6. No captions on the System / Format / Speed boxes (they widened the UI);
   update docs and dev docs.
7. β for Betamax / Betacam.
8. Commit, push, release; new screenshots attached to the release.
9. Remove the text at the bottom of the form; re-cut the release.
10. Screenshots in dark mode (project rule); clean up logs / docs in the repo.
11. Downloads table in the release notes (generator + workflow).
12. Full tape format names, a hard rule not to alter them (1" Type-B,
    1" Type-C, 2" Quad; S-VHS rather than Super VHS).
13. Re-cut v4.3.0 with the fixes instead of a v4.4.0.

## Findings
- `rfSourceSampleRate` was already written in Hz; the gap was that the rate
  came only from `--frequency` (default 40). FLAC captures store kHz as Hz.
- `--fm-audio-notch` bailed on formats without FM audio, so stock-on was unsafe.
- The form moved 70 widget positions over 7 state changes (combos sizing to
  contents, the note label growing); 0 after.
- An 11.7 GB PAL Hi8 FLAC capture had a stale STREAMINFO sample count (51 s).
- The first screenshots were rendered in Qt's light default; the launcher
  applies its own Fusion dark theme in `main()`, which the render script
  skipped.

## Commits (fork/master)
- `4012943` fix(spec): skip the FM notch with a warning on formats without FM audio.
- `97c4ae3` feat(cli): RF rate from the FLAC header when `--frequency` is absent.
- `7626b81` feat(launcher): ire0-adjust and FM notch dropdowns, chroma phase, update check.
- `cf4f537` build: Windows installer and .deb packages, version stamping.
- `ad3da75` fix(launcher): note label on its own row.
- `188cbd1` feat(launcher): profile, input format and rate from the file name.
- `20bfb8a` fix(launcher): match `28p6msps`-style rate tokens.
- `a5921ba` feat(launcher): System / Format / Speed selector.
- `abccd4c` feat(launcher): keep the form still; profile JSON only when ticked.
- `bc6ce33` feat(launcher): File / Update menu bar; "Launch tbc-analyse".
- `446d6a8` feat(launcher): automatic `--mt-distance-size`.
- `72ed32e` feat(launcher): β labels for the Beta family.
- `684c86f` docs(cli): `--help` for the FLAC rate default and the notch skip.
- `006d692` ci: version stamping in the per-platform test workflows.
- `5b6a670` docs: README, dev note, layout check, screenshots.
- `c511d3f` feat(launcher): drop the note text under the form (into tooltips).
- Later: dark-mode screenshots + project rule; logs and restore points moved
  out of the repository root.

## Release
A v4.4.0 was cut (tag moved once, from fef7346 to c511d3f, before a release
existed) and published from run 48006104513. Its first CI run of the
installer / .deb steps passed. Later, after the dark screenshots, the
Downloads table and the full format names, it was deleted and re-tagged at
e0b2c45, and that rebuild was cancelled: the user wanted v4.3.0 re-cut
instead, with no v4.4.0. v4.3.0 (release and tag) was deleted and re-tagged
on current master. Its hand-written Highlights were restored on top of the
generated notes (Downloads, Screenshots, changelog).

## MT memory measurements (PAL_HI8, 40 MHz, 36-thread host)
| threads | distance | peak RSS |
|---|---|---|
| 8 | 20 | 1437 MB (45 s) |
| 8 | 80 | 2244 MB (45 s) |
| 16 | 40 | 2629 MB (45 s) |
| 16 | 80 | 3715 MB (45 s), 4241 MB (180 s) |

Model: 0.8 GB + 50 MB x threads + 2.8 B x samples/field x threads x distance.
Auto = largest distance <= 120 within half of available memory and >= 2
segments per thread; floor 10.

## Verification
- `cargo test -p tape-decode-cli`: 5 passed.
- FLAC decode without `--frequency`: rate taken from the header, sidecar
  `rfSourceSampleRate: 40000000.0`; notch skipped with a warning on Quadruplex.
- `decode_selftest.py` and the bundled `--selftest`: SELFTEST OK.
- `scripts/dev/check_launcher_layout.py`: nothing moved.
- Each split commit's file state smoke-tested offscreen before committing.

## Open items
- tbc-analyse is not bundled in the packages (found on PATH or beside the exe).
- Untracked files left at the repository root (not in git): two 150 MB
  `decode-rust-gui-linux_*` test zips, `RESTOREPOINT_*_20260704/20261009/
  20260711` zips and notes, `RELEASE_REBUILD_V2.0.0_20260711.md`.

## 2026-12-11: params JSON input mode
Request: "Fix JSON filter prarams input mode"; then "1 & 2 schema should
follow vhs-decode python and should have a notes tab in the readme".

Faults found in the old "Use profile JSON file" mode: Auto MT assumed 50
fields/s for any JSON; the sidecar recorded System UNKNOWN for
`--profile-file`.

Done (fork/master 225b5b5):
- d0e680a sidecar System from the profile's line standard / colour system
  when there is no profile name (PAL, NTSC, MPAL, SECAM, 405, 819).
- 78c8c6f `--params-file` / `--params_file`: vhs-decode `--params_file` schema
  (`sys_params`, `rf_params`, vhs-decode names) applied over the profile;
  mapping in `crates/tape-decode-cli/src/profiles/params.rs`; unknown and
  unsupported keys reported and unchanged; write-profile validates and logs.
- 5661994 launcher "Use params JSON file" (profile stays selected); Auto MT
  field rate = 2 x the file's FPS when set; Open params JSON in File menu.
- d4856c3 self-test: composite probe with a params file.
- 225b5b5 README Notes section (schema, mapping table, unsupported keys,
  sidecar System), dev note, dark screenshots re-rendered as 4.3.0.

Verification: CLI tests 11 passed; vhs-decode's full PAL VHS dump applied to
PAL_VHS gives an identical profile; SELFTEST OK; layout check nothing moved;
launcher with an FPS 29.97 params file sets Auto MT to 59.94 fields/s.
No release cut.

## 2026-12-11: thread, IRE0 and FM notch defaults
Requests: "some users are reporting slower overall performance, is the auto
selection should use logical CPUs not HT-threads to set auto also make
ire0-adjust to backportch + h-sync stock"; "also update fm audio notch to
profile default (on for 8mm / ntsc betamax hifi)".

Benchmark (i9-7980XE 18C/36T, PAL_HI8 40 MHz FLAC, offset 30 s, distance 40,
75 s): 18 threads 1080 MB luma (1000 fields at 44.3 s); 29 (old default,
80 % of logical) 1022 MB (45.1 s); 36: 1025 MB (46.7 s).

Done (fork/master):
- 5fada22 fm_audio_channels gains optional channel_2/3_freq; the notch is
  applied at every carrier; params names fm_audio_channel_2/3_freq.
- b30aa12 notch Q 1 moved HI8 -> VIDEO8 (Hi8 inherits); BETAMAX_HIFI gets
  carriers 1.38/1.68 and 1.53/1.83 MHz and notch Q 1. Carrier source: a
  Pioneer service manual table (L 1.38/1.53, R 1.68/1.83); not tested on a
  real NTSC Beta Hi-Fi capture (none available locally).
- df45bb3 Threads default = physical cores (decode_runtime.physical_core_count:
  /sys topology within affinity, GetLogicalProcessorInformationEx, hw.physicalcpu).
  Windows/macOS paths not run here.
- c071251 IRE0 adjust stock Back porch + H-sync; FM notch stock Profile default.
- bd6fbd9 README, dev note, screenshots.

Verification: cargo test tape-decode + tape-decode-cli pass (11); SELFTEST OK;
layout check nothing moved; launcher preview shows --mt-threads 18
--ire0-adjust backporch,hsync and no --fm-audio-notch; NTSC_BETAMAX_HIFI
decode builds the 4-carrier notch. No release cut.

## 2026-12-11: performance against upstream; build fixes; Auto level
Requests: "see if there is any profroamce diff with upstream?"; then "apply
fixes and make auto selection more robust based on real hardware selection".

Findings (i9-7980XE, PAL_HI8 40 MHz FLAC, offset 30 s, single thread, 60 s):
- upstream a2206f0, nightly, -C target-cpu=x86-64-v3: 412-416 MB.
- fork, stable, -C target-feature=+avx,+avx2 (fork CI v3): 138 MB. 18 call
  sites into compiler_builtins software fma (no FMA in the feature set).
- fork, stable, target-cpu=x86-64-v3: 377 MB; nightly adds ~4 %
  (nightly_portable_simd kernels).
- Fork code matched upstream up to 78c8c6f; 5fada22 (setup-only notch change)
  measured 7-11 % slower steady-state under 16 codegen units (sosfiltfilt,
  Decoder::decode, try_get_pulses codegen shifted); not JCC alignment, not
  heap/env layout. With codegen-units = 1 it is 2 % faster than upstream.
- Final tree as new CI builds it: 7.0 MB/s vs upstream 6.89 MB/s steady,
  identical output; at 18 threads 29.2 MB/s vs 20.3 for the old CI build.

Done (fork/master 163b50c):
- 5182c59 codegen-units = 1.
- d723024 CI: -C target-cpu=x86-64[-vN] via --config target.<triple>.rustflags
  (appends to .cargo/config.toml; RUSTFLAGS had dropped Windows crt-static and
  link args), nightly toolchain, all four workflows.
- bb2afaa `tape-decode cpu-level` (std runtime detection incl. XGETBV).
- 7653040 Auto: ask v1 build for the level, run only builds <= it; fallback to
  the old probe; launcher names the level, greys out higher ones; self-test.
- 163b50c README, dev note, screenshots.

Verification: cargo test pass; SELFTEST OK (and fails when no build answers
cpu-level); layout OK; simulated v3 host with stand-in builds: v4 never run.
CI dispatch (no release) run 48711639661 started to check nightly builds.

## 2026-12-11: v4.4.0 cut; packaging bug found
Request: "New cut". Screenshots rendered as 4.4.0 (6f863b8), tag v4.4.0 pushed,
CI run 48715421516 created "Tape Decode v4.4.0" (Latest); Highlights added and
decode-rust-gui_4.4.0_*-dark.png attached (20 assets).

Check of the released Linux x86_64 AppImage: the level builds are correct
(v3 3946 vfmadd, v4 3860, v1 1613), but PyInstaller placed them at
target-x86-64-vN/<triple>/release/tape-decode/tape-decode (--add-binary DEST
is a directory; the scripts passed the file path). The launcher looks for
.../release/tape-decode, finds a directory, and falls back to the bare v1
build, so every packaged decode ran v1 (2.31 MB/s single-thread here vs 7.0
for v3). Pre-existing: 4.3.0 and earlier are affected the same way.

Fix: f29050d^ scripts/ci/build-{linux,windows,macos}-decode-bin.py dest =
target-x86-64-vN/<triple>/release; self-test 4d fails when bundled level
builds exist but the resolver picks the bare build (checked with stand-in
bundles: broken layout -> bare, fixed -> v4). Test CI run 48719200016.
v4.4.0 as published still has the packaging bug; re-cut pending the user.
Test CI 48719200016: all six jobs passed (x86-64 self-tests include 4d). Its
Linux x86_64 AppImage bundles target-x86-64-vN/<triple>/release/tape-decode;
a decode under Auto ran the v4 build at 7.28 MB/s single-thread (published
v4.4.0: 2.31 MB/s, bare v1 build).
