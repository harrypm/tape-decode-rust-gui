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
