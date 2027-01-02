# Launcher: View menu themes and the tape-decode command reference (2027-01-02)

Commits on master: `7212ec0` (View menu themes), `a829b73` (Help > tape-decode commands).

## Input

1. A View menu with System / Light / Dark, the stock theme dark, with the palettes tbc-tools uses.
2. A Help tab added on the way was taken out again: "Remove that new tab..".
3. > under help I want the entire tape-decode command list this can be actively updated every update
4. > sanity check this https://github.com/harrypm/tape-decode-rust-gui/issues/5
5. > then commit, push and merge everything into main and make a local test release before running any actions on GH

## View menu themes (`7212ec0`)

- View > System / Light / Dark, one ticked. Dark is the stock theme; the choice is kept in QSettings
  `view/theme` and applied in `main()` before the window is created.
- System takes the OS colour scheme, dark where the OS does not say, and follows it while the launcher runs
  (`styleHints().colorSchemeChanged`). Light and Dark pin `styleHints().setColorScheme` (Qt 6.8+).
- `apply_theme(app, theme)` replaces `_apply_fusion_dark_mode`. It sets the Fusion-based `WholeTextStyle`
  once, the palette with the contrast guard (text, placeholder, highlighted text, disabled roles), and
  re-sets the style sheet on every switch.
- Bug found on the way: a switch to Light left the widgets already shown dark. The style sheet polished them
  with the old palette, and a palette change alone does not reach them; re-setting the style sheet re-polishes
  them. Tooltips take their palette from the platform, so the style sheet gives them the theme's colours.

## Help > tape-decode commands (`a829b73`)

- Help > **tape-decode commands**: "Command reference…" and one entry per command (tooltip = its summary),
  each opening the **command reference** window: commands on the left, that command's `--help` on the right
  in the fixed-width system font, the binary's path, **Copy** and **Copy all** (every page under
  `$ tape-decode <command> --help`).
- Nothing is listed by hand: `decode_runtime.tape_decode_help()` runs `tape-decode [command] --help` on the
  binary the launcher runs, and `tape_decode_commands()` reads its Commands section (clap's `help` left out).
  A release that adds a command or an option shows it with no launcher change.
- The submenu is filled when Help first opens; a binary that cannot run leaves an entry saying why and is
  asked again at the next opening.
- `--selftest` (3a): the bundled binary's help lists decode, cvbs-decode, hifi-decode, list-profiles,
  compare and write-profile, and every command's help has a usage line. Every release build checks it.

## Tests (Windows, Python 3.12, PyQt6 6.11)

- Offscreen theme test: window, menu bar, button and line-edit pixels and the tooltip background follow
  Dark -> Light -> Dark; System resolves dark offscreen; one action ticked; the setting saved.
- Offscreen command test: submenu = Command reference…, decode, cvbs-decode, hifi-decode, write-profile,
  list-profiles, compare, cpu-level; no duplicates on a second opening; decode's help 240 lines; Copy all
  8 pages. The offscreen platform has no fixed-width font; on the Windows platform the system fixed font is
  Courier New (fixed pitch).
- `scripts/dev/check_launcher_layout.py` (QSettings sent to a temp INI): all OK, with the new View and
  tape-decode commands checks. Its Help check had pinned the menu to the three links; it now expects the
  View menu and the commands submenu too.
- Each commit's tree tested on its own: the themes-only tree passes the theme test and the layout check.
- `tape-decode` built from master (release, x86-64-v3), PyInstaller folder bundle built from master with
  that binary: `--selftest` -> SELFTEST OK, including 3a.

## Issue #5 (fish login shell closes the terminal)

- Valid for v4.4.1 (`b2d1983`): `_open_linux_terminal()` ran the POSIX-sh wrapper through `$SHELL -lc`,
  which fish rejects.
- Already gone on master: `8ae673c` (Log tab, 2026-12-29) removed the terminal launch. Commands now run in
  the Log tab through `QProcess` with an argument list, no shell, so the login shell plays no part. No
  `$SHELL`, `-lc` or terminal-emulator code is left in any `.py` on master.
- Not in a release yet: no tag contains `8ae673c`. The next release fixes it.

## Screenshots

- `scripts/dev/render_launcher_screenshots.py` now also renders `launcher-view-menu-dark.png` and
  `launcher-command-reference-dark.png`.
- Not re-rendered in this session: the renders made on Windows show Windows paths (the user's home folder,
  `tape-decode.exe`, backslashes) where the README's Linux renders show a `/tmp` checkout. To be rendered on
  Linux, like the current ones.
