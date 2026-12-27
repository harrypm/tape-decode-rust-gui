# Restore Point: HiFi-Decode port, HiFi-Decode window, Windows EXE

Date: 2026-12-26
Commit: 8b26093 (branch `feat/hifi-decode`, local only, nothing pushed)
User confirmation: "This is good works fine, UI elements need some cleanup,
preview needs to be fixed to be locked to real-time on preview only, same as
preview real-time... and preview with decode these don't work properly."
Verified artifact: decode-rust-gui-windows_4.4.1-26-ga07f1ed_x86_64.exe
EXE sha256: 637E8D1F0B07FA15FD45E8EFD92C32F13B98CB505AE9243B505D5EA2B760759B
Restore zip: RESTOREPOINT_HIFI_DECODE_WINDOW_20261226.zip (`git archive` of
8b26093 without `restorepoints/`)

## What is confirmed

The user ran the hand-built Windows EXE (built from a07f1ed; 8b26093 adds a
log and a dev-script fix only) and reported that it works: the launcher, the
HiFi-Decode window and decoding.

## What is not confirmed

- The three preview modes: reported as not working properly. They play
  pieces of the audio at decode speed instead of all of it at real time.
- The window's look: reported as needing clean-up.
- Betamax HiFi decodes by ear (files are on Numbers-Server, no report yet).

## State of the code

- `tape-decode hifi-decode`: VHS HiFi, Video8/Hi8, Betamax HiFi (NTSC), with
  `--monitor` and `--stop-on-stdin-close`.
- Launcher: tool "tape-decode hifi-decode (guided)" and the HiFi-Decode
  window (`decode_hifi_gui.py`).
- Checks at this commit: 58 Rust tests; `decode.py --selftest` SELFTEST OK
  (source on Linux, and in the Windows bundle); `check_hifi_window.py
  --capture` 18 OK on Linux and on Windows; Windows v1 and v3 decoders
  byte-identical to the Linux build on three captures.

Session log: `prompt_logs/HIFI_DECODE_PORT_20261225.md`.

## Restore

    unzip RESTOREPOINT_HIFI_DECODE_WINDOW_20261226.zip -d tape-decode-restore

or `git checkout 8b26093`.