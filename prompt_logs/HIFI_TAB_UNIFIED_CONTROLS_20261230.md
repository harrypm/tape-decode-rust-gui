# HiFi decoder tab run from the launcher's buttons (2026-12-30)

Branch `feat/log-tab`, on top of 89c0251. Commits: 7cf7baf (code, checks,
README, dev note), df3ee0a (screenshots). All `[skip ci]`; nothing pushed to
GitHub.

## Prompt

05:40 "fix text lines boundary's and the control for embedded hifi-decode I
also still want the pop-out version"

Asked back, since each part could be read several ways. Answers:

- Text line boundaries: "I want the controls integrated into the main bar
  control unified controls, drop preview button" (which boundaries were meant
  was not said).
- Controls of the HiFi decoder tab: the launcher's bottom buttons run it.
- Pop-out version: the HiFi-Decode window, "Also if an error throws switch
  to Log tab".

## What was done

- The HiFi decoder tab has no transport row and no preview (no Preview Mode
  either). Start, Pause and Stop under the tabs run its decode: with the
  video decode, or alone when the tab is in view and Decode with the video
  is unticked. Pause and Stop act on the command and the tab's decode alike.
- The tab's decode is in the Log, each line marked `[hifi-decode]`: command,
  the decoder's log (warnings yellow, errors red), how it ended. The status
  at the top right shows the tab's line while its decode runs alone.
- A failed command or a failed decode of the tab brings the Log tab into
  view. A run that ends well leaves the tab in view.
- "Open in HiFi-Decode window" on the tab opens the HiFi-Decode window on
  the same capture with the tab's settings. The window itself is unchanged
  (Play, Pause, Stop, three previews); File > Open HiFi-Decode window and
  the Tool entry stay.
- Text line boundaries, as read from the screenshots of the build on this
  PC: the tab's scroll area cut the Audio Options frame and its rows in two.
  It is now at least as high as the sections the tab starts with, which are
  shown whole; opening more sections scrolls. Window 894 x 637 px with the
  tab (614 high before). Whether this is what was meant is to be confirmed.

## Checks

| Check | Where | Result |
|---|---|---|
| `check_launcher_layout.py --capture` | Windows 10, off-screen, t22x4.flac hard-linked under a Video8 name | 26 of 26 |
| `check_launcher_layout.py --capture` | Decode PC (Linux), off-screen, `Video8_NTSC_1min_testing_2025-05-14_08-15-53.flac` | 26 of 26; the tab's FLAC (6,266,008 bytes) equals the one `hifi-decode` writes |
| `check_hifi_window.py --capture` | Windows display (`QT_QPA_PLATFORM=windows`) and Linux off-screen | 30 of 30 each |
| Decode from the buttons, on the Windows platform plugin without a window on the display | this PC | Start, Pause (`HiFi: Paused at 0:00:25 of 0:02:43 (15 %)`), Resume, finished; Log as in `docs/images` style |
| Bundle steps of `build.yml` by hand (`exe_build5.ps1`) | this PC | `SELFTEST OK`, `WINDOWS_ICON_OK`, ZIP, installer compiled |

Build: `L:\tape-decode-exe-build\decode-rust-gui-windows_4.4.1-77-gdf3ee0a_x86_64`
(folder), `.zip` sha256 7388A63E460B581842F137A5E9C8F1BF00489A7ADC84C5D35753F98B1A6A78C9,
`_setup.exe` sha256 7E2E68B8990380AD216F7CD3D240E3992AD1CD7FF7E544B2D5CE51E53BE71944.
Window visible after 0.51 to 0.56 s; the build of 2026-12-29 measured the
same today (0.52 to 0.54 s), so the 0.45 s of yesterday is the machine, not
the code.

## Found on the way

- `check_hifi_window.py` fails "nothing is cut off" on Windows with
  `QT_QPA_PLATFORM=offscreen`, at 89c0251 as well: the off-screen plugin has
  no Segoe UI and measures every digit 12 px wide. On the Windows display
  the dial text boxes fit ('0.0065' is 33 px in a 60 px box). The script
  sets off-screen by default; on Windows run it with
  `QT_QPA_PLATFORM=windows`.
- `decode.py --selftest` from a bare copy of the Python files fails "cpu-level
  gave no x86-64 level", at 89c0251 as well: such a copy has no level
  builds. The bundle's self-test passes.
- In one screenshot run with the launcher on the desktop, the tab in view
  was the form again 0.3 s after the script had put the HiFi decoder tab in
  front, and Start ran the video decode. Not reproduced in four further runs
  (two on the display, two off-screen); no code path was found that changes
  the tab there. A wheel or click of the live desktop reaching the tab bar
  is the likely cause, not shown. Screenshot scripts now lay the window out
  with `WA_DontShowOnScreen`.

## Not checked

- Anything on a real display by a person: the tab, the buttons, the Log.
- macOS.
- A video decode and the tab's decode started together on a real capture
  through the buttons (the check starts the tab's decode with the video
  command replaced by a stand-in; pausing both was checked each alone).
- Pre-start errors (file not found, value not a number) still show a
  message box and do not switch tabs: nothing is written to the Log then.

## Second prompt: the tabs (f392aa7, 185e6fc)

A screenshot of the 4.4.1-77-gdf3ee0a build with "fix the ui tabs and add this
to by best pracices GUI doc notes", then "Also \"Video Decode\"".

In the screenshot the tabs stand on a line of their own, with a gap and the
form's box under it: a bare `QTabBar` over a `QStackedWidget`, and a
`QGroupBox` around the form.

- The pages are the tabs of a `QTabWidget`; its pane is the one frame around
  a page and joins the tab in front. The form has no box of its own.
- Tab names: "Video Decode", "HiFi Decoder", "Log".
- The status at the top right is the tab widget's corner widget.
- The HiFi-Decode panel in the tab shows the pane's ground instead of a
  darker block of its own; the HiFi-Decode window is unchanged.
- `check_launcher_layout.py` keyed widget shapes by `id()`; the tab bar Qt
  makes inside a `QTabWidget` gets a new Python object on each look, so the
  check reported moves that did not happen. Keyed by `sip.unwrapinstance`.
- Notes added to `AI Notebook/best-practices.md` under "Tabs" and listed in
  `AI rules index.md`.

Checks: `check_launcher_layout.py --capture` 26 of 26 on Windows and on the
Decode PC; `check_hifi_window.py --capture` 30 of 30 on the Windows display
and on Linux; tab row looked at enlarged (Windows platform plugin, window
not shown on the display). Screenshots in `docs/images` rendered again.

Build: `L:\tape-decode-exe-build\decode-rust-gui-windows_4.4.1-80-g185e6fc_x86_64`
(folder), `.zip` sha256 03F640807CC800E5EC8653225B91ACF062D39CF89DDA20F857978865A3E28095,
`_setup.exe` sha256 08B45CA3795DBE667A08F32C82CE7F25D1ABCFC9733B7AA762D3B1EFF5A09B73.
`SELFTEST OK`, `WINDOWS_ICON_OK`. Built while a launcher of the 77 build was
running a decode of the user's; that one was left alone (the build writes to
its own folder). Time to window not measured again, so as not to open test
windows over that decode.

Not checked: the built EXE's window by a person; macOS.

## Third prompt: clipped "g", Help menu, the binary (48b4508, 97e8207, 0f22fb8)

"fix log. the "g" is clipped add a rule for clipp text boundrys... add a help
top drop-down and link to tbc-tools wiki and tape-decode wiki and readme for
now. also update this working binary to the one with cvbs-decode stuff added
from upstream too (my repo)"

### The "g"

Measured on the Windows platform plugin (window laid out, not shown on the
display), Segoe UI 9 pt, 16 px high, 3 px under the line:

| "Log" tab | rectangle of the name | rows of ink | drawn free |
|---|---|---|---|
| in front | 20 x 16 at y 6 | 12 (rows 10 to 21) | 12 |
| behind, before | 20 x 14 at y 8 | 11 (rows 11 to 21) | 12 |
| behind, now | 20 x 16 at y 7 | 12 (rows 11 to 22) | 12 |

Qt clips a text to the rectangle its style draws it in, and Fusion's
rectangle for the name of a tab that is not in front is two pixels lower.
`WholeTextStyle` (a `QProxyStyle` over Fusion) makes it as high as the font.
Everything else surveyed has its font's height: 51 texts on the form, 46 on
the HiFi Decoder tab, 12 on the Log tab; the Log's own lines (Courier New
9 pt, "gjpqy" plain and bold, first and last line of the view) are whole.
Only the number boxes' inner edit is 15 px for a 16 px font, Qt's own, and
digits have nothing under the line.

`check_launcher_layout.py` has the check (rectangles of every text, rows of
ink of every tab name, in front and behind). With the fix switched off on
the Decode PC it fails with "'Log' behind: 11 of 12 rows": the row was lost
on Linux too.

This is likely what "text lines boundary's" of the first prompt meant.

Rule added to `AI Notebook/best-practices.md` ("Text boundaries: no clipped
text") and listed in `AI rules index.md`.

### Help menu

Help, after File and Update: Tape Decode wiki
(`https://github.com/harrypm/tape-decode-rust-gui/wiki`), tbc-tools wiki
(`https://github.com/harrypm/tbc-tools/wiki`), README
(`https://github.com/harrypm/tape-decode-rust-gui#readme`). The tbc-tools
wiki and the README answer 200; the Tape Decode wiki has no page yet and
GitHub answers 302 to the repository's front page.

### The binary

Nothing to update was found, so nothing was changed:

- `git fetch --all`: `origin/master` is 8cc76e6, `origin/feat/cvbs-sync`
  d635883, `origin/feat/tape-sync` e468761. All three, and the local
  `feat/cvbs-decode` (dbb5c58), are ancestors of `feat/log-tab`.
- `harrypm/tape-decode-rust` is the same repository under its old name.
  `namazso/tape-decode-rs` has no commit after 2026-11-07;
  `oyvindln/vhs-decode` none after 2026-12-08 and none to `cvbsdecode`
  since the port.
- The 49 Rust and Cargo files of the working tree equal those the bundled
  `tape-decode.exe` builds were compiled from (2026-12-29 07:07 to 07:11;
  last commit to `crates/` is 7424a9f of 2026-12-28).
- The built EXE lists MPAL_CVBS, NTSC_CVBS, PAL_CVBS and SECAM_CVBS.

Asked the user which binary or which CVBS change is meant.

### Checks and build

`check_launcher_layout.py --capture` 28 of 28 on Windows and on the Decode
PC; `check_hifi_window.py --capture` 30 of 30 on the Windows display and on
Linux. Screenshots rendered again (Help in the menu bar).

Build: `L:\tape-decode-exe-build\decode-rust-gui-windows_4.4.1-84-g0f22fb8_x86_64`
(folder), `.zip` sha256 A3B0F2320B4E91A81F9E54CC17876B33BE5FE0A8D9DBD3A4F5FC0645D8CF3EEA,
`_setup.exe` sha256 7CCA72598BF7787D086C7FE57FD6374A5C769DA4991553EED49EC9E2E2BE8A3B.
`SELFTEST OK`, `WINDOWS_ICON_OK`. Window visible after 0.53 to 0.58 s, the
80 build 0.53 to 0.57 s in the same run: the proxy style costs nothing
measurable.

Found on the way: `QTabBar.initStyleOption` can be called from outside on
the Windows venv's PyQt6 but not on the Decode PC's ("no access to protected
functions"), both 6.11.0; the check fills in the tab's style option itself.
`decode_launcher.py`, `decode_hifi_gui.py` and `README.md` are stored with
CRLF in the repository (since before this branch); a blob for them made with
`git hash-object --path` comes out LF and shows every line changed.

Not checked: the built EXE's tab row by a person; the Help entries opening a
real browser (the check stands in for it); macOS.

## Fourth prompt: the Tool list and cvbs-decode (838a355, a4d9e44, f09b8c8)

Asked which binary was meant, the user answered "Well its missing" with a
screenshot of the open Tool dropdown of the 80 build (decode, two
hifi-decode entries, list-profiles, compare, write-profile, the last three
with "(Log tab)"), then "git rid of the extra tab under tool and add
cvbs-decode".

CVBS decoding was in that build, as the last entry of the Format dropdown
under the decode tool; the Tool list had nothing for it.

Asked back:

- Which entry is the extra one: answered "2/4", read as the second and the
  fourth choice offered: remove "hifi-decode (guided)", and take "(Log tab)"
  out of the three names.
- How to add cvbs-decode, the binary having no such command: answered "Real
  cvbs-decode command".

### Done

- `tape-decode cvbs-decode` (cli.rs): `decode` for the CVBS profiles alone.
  Same arguments, same decode; a profile that is not a baseband one is
  refused before an output file is made. `decode` takes CVBS profiles as
  before.
- Tool list: decode (guided), cvbs-decode (guided), hifi-decode (HiFi-Decode
  window), list-profiles, compare, write-profile.
- cvbs-decode (guided) builds `tape-decode cvbs-decode` from the form and
  offers the CVBS profiles alone (Format fixed and disabled, System the
  systems that have one, file names set the system only).
- hifi-decode (guided) removed with its options, command builder and checks
  (303 lines out of `decode_launcher.py`). HiFi stays in the HiFi Decoder
  tab and the HiFi-Decode window.
- Self-test: the bundled binary must have `cvbs-decode`.
- Screenshot `launcher-hifi-dark.png` replaced by `launcher-cvbs-dark.png`.

### Checks

| Check | Where | Result |
|---|---|---|
| `decode` against `cvbs-decode`, PAL_CVBS, `--mt-threads 4`, `testing_capture_2026.05.11_15.13.46_cvbs_pal_rf_16-bit_17.9msps.flac` | Decode PC | same `.tbc` (2,138,635,100 bytes, sha256 1e55c6a21e31008269ecd2faec6484dfd37b59ef09cc848b9458fc4dd3a2f84b), metadata equal, 3010 fields |
| `cvbs-decode --profile PAL_VHS` | Decode PC, and the built Windows EXE | exit code 1, no output file |
| cvbs-decode from the launcher's Start on that capture | Decode PC, off-screen | command `tape-decode cvbs-decode ... --profile PAL_CVBS`, exit code 0, status "3010 fields", `.tbc` sha256 as above |
| `check_launcher_layout.py` | Decode PC (no capture) 28 of 28; Windows 10 with `--capture` 30 of 30 | pass |
| `check_hifi_window.py --capture` | Windows display | 30 of 30 |
| `decode.py --selftest` | Decode PC | `SELFTEST OK` |
| Bundle steps by hand | this PC | `SELFTEST OK`, `WINDOWS_ICON_OK` |

Windows level builds made again from the tree in
`L:\tape-decode-exe-build\src` (`rust_levels.ps1`, nightly 1.103.0 of
2026-12-24): v1 5,808,128, v2 5,820,416, v3 5,890,048, v4 5,779,456 bytes.
This CPU is x86-64-v3: the v4 build does not start here (0xC000001D); its
file holds the new command's text.

Build: `L:\tape-decode-exe-build\decode-rust-gui-windows_4.4.1-88-gf09b8c8_x86_64`
(folder), `.zip` sha256 959508F5877CD90A1DCDAB1815090DFA06951A71AD0EC09FCB689B2D286DE591,
`_setup.exe` sha256 946F3AD563C4A48357C2C568D3EE4F9101D33CD7E5EF0786589EAF581A2796FA.

### Not checked

- A CVBS decode on Windows (no CVBS capture on this PC); the Windows binary
  was run for its help and its refusal only.
- macOS, Linux arm64, Android: no build of the new binary made.
- The built window by a person.
- "2/4" was read as two choices; if only the second was meant, the three
  names want their "(Log tab)" back.
