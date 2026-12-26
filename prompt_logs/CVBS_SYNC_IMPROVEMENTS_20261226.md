# CVBS sync improvements - session log, 2026-12-25/26

Two branches, neither pushed:

- `feat/cvbs-sync`, on `feat/cvbs-decode` (dbb5c58): CVBS only. Tape
  profiles decode byte-identical to before.
- `feat/tape-sync`, on `feat/cvbs-sync`: the same measurements for tape,
  and two vertical-interval fixes that showed no effect on CVBS.

`backup/sync-improvements-20261225` is the earlier single branch.

## Requests

1. "I would like to optimize it to be lighter, faster and more accurate for
   locking a line/field/frame on unstable sources."
2. "Do a full wave of improvement, but also do notations for an upstream
   commit to also apply these fixes to the Python version."
3. "Only focus on CVBS" - answered as: split into two branches; simulate an
   unstable CVBS source, none being at hand.

## feat/cvbs-sync

| Change | Effect |
|--------|--------|
| Each line's own blanking (back porch median) and sync tip (median) set its start | Line start RMS error, input samples: PAL 40 MHz 0.892 -> 0.042, NTSC 40 MHz 0.794 -> 0.054, PAL 17.9 MHz 0.066 -> 0.028 |
| Level estimate percentiles over at most 2^15 samples | The selection was 19 % of a single-threaded PAL CVBS decode's instructions; picture unchanged |
| syncConf from the picture lines, by magnitude, limit 0.2 us | See table below |
| PAL lines steadied by the colour burst | See tables below |
| `scripts/dev/simulate_unstable_cvbs.py`, `compare_cvbs_lock.py` | The simulator and scorer used here |

Simulated sources (hacktv colour bars, time-warped; SYNTHETIC). Picture RMS
error in IRE against the same build's decode of the undistorted source,
median field / worst field, and fields at syncConf 45. Base is
`feat/cvbs-decode`.

| Source | Base error | Branch error | Base at 45 | Branch at 45 |
|--------|-----------|--------------|------------|--------------|
| PAL, wow + line jitter | 0.200 / 0.36 | 0.145 / 0.16 | 296 of 297 | 4 |
| PAL, + head switch, 38 dB | 2.121 / 3.84 | 1.060 / 1.41 | 297 | 5 |
| PAL, + 24 dB, dropouts | 10.917 / 18.03 | 6.235 / 8.82 | 297 | 97 |
| NTSC, wow + line jitter | 0.078 / 0.08 | 0.078 / 0.09 | 352 of 352 | 4 |
| NTSC, + head switch, 38 dB | 0.776 / 0.80 | 0.778 / 0.80 | 352 | 4 |
| NTSC, + 24 dB, dropouts | 5.408 / 10.78 | 5.431 / 10.66 | 352 | 57 |

No build had a decode fault, a duplicated field or a field order error on
any of them. NTSC was already at the noise floor through its burst lock.

Captures, PAL burst steadying off (`--disable-burst-hsync`) and on: scatter
of the decoded lines about their 33-line trend.

| Capture | Burst phase, degrees | Sync edge, output samples |
|---------|----------------------|---------------------------|
| PAL HackDAC 40 MHz | 1.040 -> 0.557 | 0.0174 -> 0.0147 |
| PAL 17.9 MHz | 2.277 -> 0.664 | 0.0292 -> 0.0183 |
| PAL-M hacktv (synthetic) | 0.099 -> 0.097 | 0.0039 -> 0.0039 |

Verified on the branch build (sha256 0ebf4d1fb7f1847e...):

- `cargo test --release`: 11 passed.
- Tape: luma, chroma and field metadata byte-identical to the base build on
  PAL VHS India, NTSC VHS Spiderman, NTSC VHS LP and Tomas 630B.
- Serial and 6-thread output byte-identical on PAL and NTSC HackDAC, PAL
  17.9 MHz, PAL-M synthetic and the PAL weak simulation.
- Speed against base, 6 threads, machine in use: 59 -> 61, 88 -> 92,
  125 -> 117, 61 -> 59, 60 -> 47 f/s on five captures; no consistent change.

## feat/tape-sync

| Change | Effect |
|--------|--------|
| The three composite measurements for tape too | syncConf 45: PAL VHS 279 of 519 -> 11, NTSC VHS 712 of 759 -> 1, Tomas 630B 336 of 336 -> 5. Line start RMS: 6.383 -> 6.403, 2.002 -> 2.002, LP 5.669 -> 5.655 |
| Vertical interval over half a field on is the closing one | NTSC VHS LP: 4 faults, 4 duplicated fields -> 0 |
| Interval found end before start gives no field order vote | Tracking-shift PAL SP, with the above: faults 99 -> 41, duplicated 82 -> 24 |

Build sha256 900d2bb539aca2fe...: `cargo test` 11 passed; CVBS output the
same as the CVBS branch's on two captures. Serial against multithreaded was
checked on the earlier single branch, not again after the split.

## Mistakes found and corrected on the way

- The "8.5 % memset" of the first profile was valgrind's byte-wise memset.
  No allocation work was done.
- A baseband profile's `color_system` is monochrome inside the decoder. The
  first split dispatched the burst lock on it, which would have turned the
  NTSC lock off, and the porch window's burst test never applied. Caught
  before commit by the PAL lock not running; the spec now carries the
  burst's system.
- Two simulator faults produced false errors: line jitter with its knots
  off the sync edges, and hacktv's NTSC at 40 MHz having a rounded line
  length (40.5 MHz gives 2574 exactly).

## Not done / open

- No capture of a genuinely unstable CVBS source. The simulation warps burst
  and sync together; a recorder's composite output regenerates its colour on
  a crystal, so there the burst does not time the lines. The PAL steadying
  follows the local trend and gives up on scattered fields, but that case is
  untested. `--disable-burst-hsync` turns it off.
- With no noise the PAL steadying costs 0.02 IRE (0.126 -> 0.145).
- Nobody has looked at the decoded video; all comparisons are numerical.
- The syncConf limit (0.2 us) and margins (12 lines) are choices.
- 41 faults remain on the tracking-shift tape, nearly all between 163 and
  172 s where the tape speed swings; one at 124 s was not traced.
- `PulseSample.start` is still an integer.
- `cargo fmt --check` reports differences in files this work did not touch.
- No Windows or macOS build. The launcher is unchanged.
- The Python changes in `docs/VHS_DECODE_SYNC_FIXES.md` are unwritten.

## Decode PC

Builds `/tmp/cvbs_port/td_base`, `td_cvbs`, `td_tape`; simulated captures in
`/tmp/cvbs_port/sim/` (2.5 GB, all named `SYNTH_*`).