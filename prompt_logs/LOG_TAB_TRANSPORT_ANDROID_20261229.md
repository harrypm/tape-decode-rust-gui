# Log tab, Start / Pause / Stop, status label, Android build - Prompt Log

**Started:** 2026-12-29
**Branch:** `feat/log-tab` on master 0543b9c.
**Machines:** Windows workstation (repo edits, off-screen Qt checks with the
venv in `L:\tape-decode-exe-build`, the EXE build there), Decode PC (Linux
checks, real decodes, the Android build).

## Prompts

1. 06:17 "add logging to a tab on the GUI instead of a pop out terminal
   window for all platforms, under arm releases add Android builds"
2. 06:44 "merge/rebase with cvbs-update so we have one build with all current
   updates". No branch of that name exists on GitHub, Forgejo, the Windows
   clone or the Decode PC clones; `feat/cvbs-decode`, `feat/cvbs-sync` and
   `feat/tape-sync` are ancestors of master. Asked; answer: "CVBS is in,
   nothing more". `update-window` (two commits on the Decode PC) stays out.
3. 06:48 "We need start/stop/pause buttons rather then launch for Tape/CVBS
   HiFi has its own GUI as we will not have a terminal to kill to force stop
   anymore" and "Would not hurt to add an FPS / Status label in the top right
   either"

## Commits (all `[skip ci]`, nothing pushed to GitHub)

1. 8ae673c Launcher: the started command's output on a Log tab
   (`decode_log.py`: `LogPanel` on `QProcess`, `AnsiText` for the decoder's
   colours); the terminal emulator, `cmd.exe` and AppleScript code removed.
   Self-test item 8 runs `list-profiles` on the panel.
2. 076aa29 Screenshots with the Log tab.
3. 046cc11 Start, Pause and Stop in the action row in place of "Launch
   selected tool"; status label over the right end of the tab bar
   (`DecodeProgress`: field count and FPS from the tail of the `.tbc.json`
   once a second, the decoder's own lines otherwise).
4. 84a8501 Screenshots with the buttons and the status.
5. 175ec2b Android: `scripts/ci/build-android.sh`, the `android-cli` job in
   `build.yml`, the Android row of the release notes' download table,
   `docs/ANDROID.md`, README.

## Design decisions

- One process, the one the launcher started. Pause is `SIGSTOP` / `SIGCONT`
  on Linux and macOS and `NtSuspendProcess` / `NtResumeProcess` on Windows;
  Stop is kill. No job object and no change to the decoder: it keeps its
  `.tbc.json` complete after every field, so a killed video decode leaves
  usable files.
- The HiFi decoder tab and the HiFi-Decode window keep their own transport.
- The status label has a fixed width in the tab bar's empty end, so no text
  of it can move the form.
- Android: the PyQt6 launcher has no Android build, so the Android asset is
  the `tape-decode` command line for `aarch64-linux-android` (API 24,
  16 KiB segment alignment), meant for Termux. The job is
  `continue-on-error`, so a failed Android build cannot hold a desktop
  release back.

## Checks

- `scripts/dev/check_launcher_layout.py`: 20 of 20 on Windows and on Linux.
- Linux, Video8 capture, video decode: through the Log tab = the command run
  directly (md5 of `.tbc` and chroma). Paused five seconds: state T, 0.00 s
  of CPU, 0 bytes written; paused and resumed = the direct run. Stopped part
  of the way: 169 fields in `.tbc`, chroma and metadata, metadata valid.
- Windows, Tape 22 x4 `hifi-decode` on one thread through Start: paused five
  seconds: 0.000 s of CPU, file grew 0 bytes, running time stood still, exit
  code 259 (running); resumed and finished with sha256 C3442CF9...590E, the
  reference. Stop ended it running and paused (process gone, Start enabled
  again).
- Source self-test on Linux: `SELFTEST OK`.
- EXE of 84a8501: `decode-rust-gui-windows_4.4.1-70-g84a8501_x86_64.exe`,
  107,453,285 bytes, sha256
  BD5E5F0831B261AA5A1F3169F5E7E910D38A7B4A4E0CCB6BB3EAB407EA683AF2, bundle
  self-test `SELFTEST OK`.

## Android checks (Decode PC, no device)

The binary was run under QEMU's user emulation with Android's linker and
libraries from the `termux/termux-docker:aarch64` image (`/system` exported
to `/tmp/hifi_perf/bionic/root`), against the x86-64 build of the same
commit and an `aarch64-unknown-linux-gnu` build.

| Check | QEMU 6.2 (Ubuntu 22.04) | QEMU 10.0 (Debian trixie, static) |
|---|---|---|
| `list-profiles` | 58 profiles | 58 profiles |
| `hifi-decode`, 12 s of Tape 22 (VHS HiFi, 10 MHz) | wrong: peak level 17623 %, "no carrier in 239.8 %" | FLAC md5 = x86-64 (e1515398...) |
| `decode`, 1 s of the Video8 NTSC capture (59 fields) | wrong: no sync pulses, 0 fields | `.tbc`, chroma md5 and metadata = ARM64 Linux build (60805062..., 05936d7b...) |
| library unit tests (`cargo test --target aarch64-linux-android`) | 11 HiFi tests failed (run not finished) | 49 passed, 0 failed |

- The ARM64 Linux build decodes the same second under QEMU 6.2 (59 fields),
  so the fault is QEMU 6.2 with Android's libc, not the build. Not found
  out further; a `calloc` check after dirtying and freeing large blocks
  found no non-zero memory under either QEMU.
- ARM64 against x86-64 on that second: 178,475 of 14,120,470 luma samples
  (1.26 %) differ, all by one step; 16,721 chroma samples (0.12 %) differ,
  16,681 by one step and 40 by 2 to 114.
- `build-android.sh` run three times: exit 0, binary identical to the one
  tested. The first version of its checks piped `llvm-readelf` into
  `grep -q` under `pipefail` and failed on its second run; the output is
  now read into variables first.
- A FLAC capture needs `--input-format flac` on the command line (the
  launcher always passes it): without it the file is read as raw samples
  and the decode ends with 0 fields. My first test commands lacked it.

## Decode PC incident, 07:30 to 07:35

While the emulated tests ran, the Decode PC ran out of memory: 16 kills by
the kernel's OOM killer between 07:30:58 and 07:35:15 (Firefox content
processes, two VS Code helpers, three Mailspring processes, and at the end
one `tbc-chroma-decoder`, pid 281296, 8.4 GB, of the tds worker's export).
SSH stopped answering for some minutes.

- The kernel's process tables at each kill list 88 to 89 GB resident:
  `tbc-chroma-decoder` x8 40 to 42 GB, `python3.11` x4 14.4 GB, `ffmpeg` x4
  10 GB, `tbc-dropout-correct` x8 6.2 GB, tds 8 GB. My processes
  (`qemu-aarch64` x2, `cargo`) held 0.43 to 0.45 GB in every table.
- So the memory was the tds batch that started about 07:10, but my runs
  were on the machine at the time, with up to 20 threads of CPU, and I
  cannot rule out that they were the last half gigabyte.
- I ended my processes with `pkill -9 -x` on `qemu-aarch64`, `cargo` and my
  scripts. The one `cargo` in the kernel's table was mine.
- Afterwards the remaining Android runs went one at a time, at nice 19,
  three test threads, with `oom_score_adj` 1000 so that they would be
  killed first. No further OOM kill.

## Not checked

- Android on a device or in Termux itself: only the emulation above.
- macOS: no run.
- Any real display: every GUI check ran off-screen. The user's look at the
  Log tab, the buttons and the status label is still owed.
- The workflow job on GitHub's runners (not run by rule; the script it calls
  was run on the Decode PC). It relies on `ANDROID_NDK_LATEST_HOME` being
  set on the `ubuntu-24.04` image and on that NDK having the
  `aarch64-linux-android24-clang` wrapper; the build here used NDK r25c.
