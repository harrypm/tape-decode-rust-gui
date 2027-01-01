# SECAM_QUADRUPLEX: RF high-boost band on the upper colour sideband (2026-12-31)

Branch `feat/secam-quadruplex-boost-band`, from `feat/input-format-from-extension` d0112a9 (= fork master).

## Input

Part of the tbc-tools SECAM session ("commit push current work and continue"), looking for the colour
fringes on the user's Quadruplex SECAM RF samples (1972RM, 1986F3; MISRC V2.5, 40 MHz FLAC). After the
RF boost comparison set, the choice offered was:

1. move the boost band only (no change to default output; `--high-boost 3` or `5` per tape)
2. default x3
3. leave it as is

> 1

## Findings that led here

- Grey (colourless) luma edges pick up false colour on tape and none on a clean composite capture:
  1986 countdown digits U -1.8 / V -2.5 % of range at dark-to-bright edges; 1972 U -6.2 % (the
  hardware reference capture of the same tape -2.9 %).
- The 3.6-5.0 MHz colour carrier's envelope in the `.tbc` jumps with the luma: x1.46 (D'B lines) /
  x1.84 (D'R lines) at rising edges, x0.73 / x0.66 at falling ones, settling 10-20 % higher on white
  than on black. Clean capture: 1.000 +/- 0.02.
- RF spectrum on black frames of 1986F3: FM carrier 7.759 MHz; colour lower sidebands 3.352 / 3.503 MHz
  at -31 / -32 dB, upper sidebands 12.012 / 12.163 MHz at -41 / -40 dB. The upper sideband is 9 dB down.
- The stock profile inherits `boost_bpf` 9.5-10 MHz with multiplier 0 from the `QUADRUPLEX` base, below
  the upper sideband, so `--high-boost` had nothing useful to work on.

## Sweep (profile files, `--profile-file`)

Ten band/multiplier pairs on a 4 s excerpt of 1986F3; 10-14 MHz best. 10-14 MHz with the stock band
limits, x0 / x3 / x5:

| | x0 | x3 | x5 |
|---|---|---|---|
| 1972 head: grey-edge U, rising (reference -2.9) | -6.2 | -3.9 | -3.4 |
| 1986 whole clip: countdown grey-edge V, rising | -2.53 | -1.36 | -0.93 |
| 1986 whole clip: colour noise U (% of range) | 0.824 | 0.947 | 1.004 |
| 1986 whole clip: chroma streak runs U (%) | 0.17 | 0.47 | 0.51 |
| 1972 head: colour noise U | 1.085 | | 1.186 |

The two tapes take different amounts (the 1986 tape streaks more with boost, the 1972 tape hardly),
so the boost stays a per-tape choice.

## Change

`crates/tape-decode-cli/src/profiles/profiles.json`, `SECAM_QUADRUPLEX` only:
`boost_bpf` = 10-14 MHz, multiplier 0 (5 lines; CRLF kept). README: a paragraph on the fringes and
`--high-boost 3`-`5` for SECAM Quadruplex (launcher: Extra arguments).

## Checks (Decode PC, 4 s 1986F3 excerpt `x86.flac`)

- Default decode vs the d0112a9 binary: `.tbc` and `.tbc.json` identical.
- `--high-boost 3` vs the x3 test profile, `--high-boost 5` vs the x5 test profile: `.tbc` identical
  (the test-profile JSON says `tapeFormat` "custom", the built-in profile "QUADRUPLEX").
- `PAL_QUADRUPLEX` old vs new: identical. (There is no NTSC Quadruplex profile; 819 shares the base.)
- `cargo test --release -p tape-decode-cli`: 21 passed.
- Old binary `--high-boost 3` (9.5-10 MHz band) differs from stock, as expected.

## Commands

```bash
# build (Decode PC)
RUSTFLAGS="-C target-cpu=x86-64-v3" CARGO_TARGET_DIR=target-v3 cargo build --release -j 8
RUSTFLAGS="-C target-cpu=x86-64-v3" CARGO_TARGET_DIR=target-v3 cargo test --release -j 8 -p tape-decode-cli
# decode with boost
tape-decode decode --profile SECAM_QUADRUPLEX --high-boost 3 --input-format flac --frequency 40MHz \
  --luma-out X.tbc --metadata-out X.tbc.json capture.flac
# colour
tbc-chroma-decoder -f secam -p y4m --input-json X.tbc.json X.tbc out.y4m
```

Comparison set (crops, videos, README): `M:\Decode\240p-288p Samples\SECAM A-B-C set 2026-12-31 (...)\RF boost test (Tape Decode, Quadruplex)\`.

## Not done

- A boost shaped to the measured sideband loss instead of the one-pole band.
- The slow U offset some 15 samples after an edge, which the boost does not remove.
- Launcher control for the boost (Extra arguments works).

## Merge (2027-01-01)

> Merge current code into master

- The fork's master fast-forwarded from d0112a9 to this branch (no merge commit). Pushing master starts no workflow (they run on workflow_dispatch and v* tags only).
- Not yet tried by the user on their own capture.
