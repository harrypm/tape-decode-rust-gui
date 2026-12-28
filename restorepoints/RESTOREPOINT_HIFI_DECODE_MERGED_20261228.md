# Restore Point: HiFi-Decode merged into master

Date: 2026-12-28
Commit: b8f1a2d (master; e3a3686 is the last code change)
User confirmation: "All is good push"
Verified artifact: decode-rust-gui-windows_4.4.1-49-ge3a3686_x86_64.exe
EXE sha256: 698E8D096FF645C9EE5959B6DE54421DD51DE4D05FAE630599BAB4AC335BCAF8
Restore zip: RESTOREPOINT_HIFI_DECODE_MERGED_20261228.zip (`git archive` of b8f1a2d without `restorepoints/`)

## What is confirmed

The user ran the hand-built Windows EXE of e3a3686 and reported that all is
good: the launcher, the HiFi-Decode window, the notice boxes and transport
buttons, the spacing above them, and the previews with sound, Preview
real-time playing at the decoder's speed.

## What is not confirmed

- The Decode HiFi tab started together with a real video decode in a
  terminal (checked with the terminal stubbed).
- Betamax HiFi decodes by ear (files on Numbers-Server).
- Whether removing the checkbox frames was the "text selection boxes" fix
  that was meant.

## State of the code

- feat/hifi-decode merged into master (merge 7ca8fbf over 51f96bc), with
  the HiFi-Decode window, previews, Decode HiFi tab and fixes after it.
- Checks: 58 Rust tests; SELFTEST OK; check_hifi_window.py --capture 30 OK
  on Linux and on Windows; check_launcher_layout.py all OK; hifi-decode on
  three captures byte-identical to the branch before the merge.

Session log: `prompt_logs/HIFI_DECODE_PORT_20261225.md`.

## Restore

    unzip RESTOREPOINT_HIFI_DECODE_MERGED_20261228.zip -d tape-decode-restore

or `git checkout b8f1a2d`.
