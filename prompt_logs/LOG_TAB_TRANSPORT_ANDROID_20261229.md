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

## Opening time of the launcher (prompt 4)

Prompt, about 08:40: "It optimizes graphical window opening time on desktop,
I want it to open as fast as possible instead of the laggy, current opening
speed without it actually even doing anything." Taken as: make the
launcher's window open as fast as possible on the desktop platforms.

Commits: 01fe4b1 (update check imports its network modules when it runs),
e1e428b (folder bundles with only the Qt in use; console window hidden on
Windows; icon files bundled where the lookup finds them).

Where the time went (Windows, EXE of 84a8501):

- Run from source the window is up after 0.28 s off-screen, 0.39 s on the
  real display (imports 0.13 s, window 0.10 s, show and first paint 0.12 s).
- The single-file EXE took 3.5 to 3.8 s to the window. It unpacks 259 MB in
  3,612 files into `%TEMP%\_MEIxxxxx` on every start and deletes them on
  exit; 143 MB of that is `PyQt6\Qt6\bin`, most of it never loaded.

Test bundles (time to the visible Qt window, 4 runs each):

| Bundle | Size | Window after |
|---|---|---|
| single file, all of Qt (as released) | 102 MB EXE, 259 MB unpacked | 3.6 s |
| single file, Qt in use only | 59 MB EXE | 1.5 s |
| folder, all of Qt | 262 MB in 3,613 files | 0.47 s |
| folder, Qt in use only (chosen) | 149 MB in 242 files | 0.46 s |

Old against new on each platform, each built from the same sources on the
same machine:

| | Old | New |
|---|---|---|
| Windows 10, window | 3.6 s | 0.44 to 0.46 s (1.8 s the first time after the files are written) |
| Linux, window, Ubuntu 24.04 container on a virtual display | 2.84 to 3.06 s | 0.23 to 0.31 s |
| Linux AppImage, `list-profiles` through it | 3.36 s | 0.44 s |
| macOS 15 Intel, window on the Mini's display | 6.0 s | 0.56 s |
| Windows ZIP / installer | 101 MB / not measured | 61 MB / 40 MB |
| AppImage / .deb | 146 / 144 MB | 93 / 71 MB |
| DMG | 88 MB | 49 MB |

How it was checked: the steps of `build.yml` were taken out of the file and
run by hand with the matrix values filled in (`exe_build5.ps1` on Windows,
`linux-pack.sh` on the Decode PC, `mac-pack.sh` on the Mac Mini, all in the
session scratchpad).

- Windows: self-test with foreign Qt DLLs beside the EXE, icon check, ZIP
  (one folder), installer compiled with Inno Setup 6. `hifi-decode` of Tape
  22 x4 through the new EXE gives the reference sha256 C3442CF9...590E.
  Final build: `L:\tape-decode-exe-build\decode-rust-gui-windows_4.4.1-74-ge1e428b_x86_64`
  (folder, `.zip` sha256 C1ACB572...D3F4, `_setup.exe` sha256 AE624736...7C8E).
- Linux (Decode PC, PyInstaller 6.8, Python 3.10, one decoder build):
  self-test, AppImage built and self-tested, `.deb` unpacked and
  self-tested through `usr/bin/decode-rust-gui`; WM_CLASS
  `decode-rust-gui, decode-rust-gui` as before; the folder bundle opens its
  window in a container that has no Qt.
- macOS (Mac Mini, macOS 15.8 Intel, PyInstaller 6.22, Rust stable):
  ad-hoc sign, `codesign --verify --deep --strict`, self-test, DMG and its
  smoke test; the window timed with `open -n`.
- `check_launcher_layout.py`: 20 of 20 on Windows after the changes.

Found on the way:

- The Windows EXE showed an empty console window beside the launcher when
  started from Explorer. With `--hide-console hide-early` it is hidden; it
  was still visible in 1 of 84 samples taken every 10 ms in the first 1.5 s
  (a flash at start). A program without any console would lose
  `list-profiles` and `--selftest` output in a terminal.
- The bundled icon files lay in folders named like the files, so the
  launcher's lookup never found them and the workflow's check passed on a
  substring. Fixed in e1e428b.
- My hand-run harness first ended every step with exit 0: `pwsh -File`
  does not pass on the last program's exit code as GitHub's pwsh shell does.
  The icon check's failure showed only in its text. The harness now ends
  each step with the exit code.
- Killing a single-file launcher leaves its unpacked folder behind: three of
  mine from today's timing (430 MB) removed from `%LOCALAPPDATA%\Temp`; 14
  older `_MEI*` folders there (about 360 MB, 2026-12-10 to 12-28) are not
  mine and were left.
- `swiftc` on the Mac Mini fails (`redefinition of module 'SwiftBridging'`
  in the Command Line Tools); the window timing used pyobjc's Quartz in the
  scratch venv instead.

Not done: no `tape-decode-rust-gui-ci` repository exists on Forgejo, so the
workflows themselves ran on no runner. Creating one and dispatching the
three `build_*_decode.yml` workflows there is the check still owed before a
release; it needs the user's word. The installer was compiled, not run (it
would have registered itself over an existing installation).

## Not checked

- The new bundles on Windows ARM64, Linux ARM64 and Apple Silicon.
- Android on a device or in Termux itself: only the emulation above.
- macOS: no run.
- Any real display: every GUI check ran off-screen. The user's look at the
  Log tab, the buttons and the status label is still owed.
- The workflow job on GitHub's runners (not run by rule; the script it calls
  was run on the Decode PC). It relies on `ANDROID_NDK_LATEST_HOME` being
  set on the `ubuntu-24.04` image and on that NDK having the
  `aarch64-linux-android24-clang` wrapper; the build here used NDK r25c.
