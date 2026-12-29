# HiFi-Decode thread scaling - Prompt Log

**Started:** 2026-12-28
**User request:** "Kill it, then begin speed optimization for using more
threads", then "continue do this autonomously".
**Branch:** `perf/hifi-threads` on master 8cc76e6: nine commits, then four more
in a second round (below), merged into master by fast-forward.
**Machine:** Decode PC (i9-7980XE, 18 cores, 36 threads, Linux Mint), nightly
and stable Rust, `-C target-cpu=x86-64-v3`. Nothing was built on the
workstation except the Windows EXE in `L:\tape-decode-exe-build`.

## Pre-work state

On 8cc76e6 a FLAC capture decoded on one reading thread, which limited
hifi-decode at 12 threads for 10 MHz captures and 8 to 18 threads at 40 MHz
(reader thread 98-100 % busy). Behind it, the main thread joined and finished
the blocks (91 % busy once the reader was relieved).

## Commits

1. 347f2bb FLAC input: the frames decode in batches on `--threads` threads
   (`--mt-threads` for `decode`), returned in stream order.
2. 36468c3 hifi-decode: the reader reads straight into block buffers the
   demodulators hand back, copying only the overlap.
3. d0ce6cc hifi-decode: the blocks finish (head switches, resampling,
   dropouts) on `--threads` threads; the writer restores the order and keeps
   the carrier and dropout tally.
4. 9e2f17f Beta HiFi playback: filter states and detector levels below 1e-100
   are set to zero once a tick, so silence stays out of subnormal numbers
   (a decode without carriers ran 25 times slower per frame there).
5. a6438b3 Zero-phase filter: 22-section cascades (the carrier band-passes
   and the head-switch detector's high-pass) run as a SIMD wavefront under the
   nightly cfg, which the release builds use: section k in lane k, at step s
   filtering sample s - k. Same fused multiply-adds per lane, so
   bit-identical; test against the scalar cascade.
6. 2c397f4 hifi-decode: each span is cut from the span before instead of a
   copy of the whole input.
7. b0b7e99 FLAC output: MD5 round constants computed once per signature.
8. d4611ae FLAC input: the frames are read on a thread of their own.
9. 5a96303 hifi-decode: each output file is written on a thread of its own.

## Measurements (Decode PC, 36 threads unless stated)

| Capture | 8cc76e6 | after 2c397f4 |
|---|---|---|
| Tape 22 x4, `PAL_VHS`, 10 MHz 8-bit FLAC (164 s) | 9.1x | 41.3x |
| Tape 22 x4, raw u8 | 12.9x | 46.1x |
| Video8, 40 MHz 16-bit FLAC (60 s) | 1.1x | 8.4x |
| TVTA1 SuperBeta, `--frequency 40` FLAC (60 s) | 1.2x | 4.9x |
| video decode, Video8 FLAC, 600 fields, `--mt-threads 18` | 40.8 s | 12.9 s (after 347f2bb, stable builds, busy machine) |

- Tape 22 x4 on 1 thread: 0.9x on 9e2f17f, 3.7x on a6438b3.

- One band-pass: 53 to 8.7 ns a sample at 10 MHz, 55 to 10.9 at 40 MHz.
- b0b7e99: MD5 2.0 s to 0.4 s of the writer's time on Tape 22 x4.
- d4611ae and 5a96303 are not timed: from their test on, the Decode PC ran
  other decodes (load average 25-46).
- Peak memory at 36 threads: Tape 22 x4 1.3 to 1.5 GB; TVTA1 2.5 to about
  6 GB (all demodulators hold a 40 MHz span at once; not a leak).

## Verification

- Every output byte-identical to 8cc76e6: 1 to 36 threads; u8, FLAC and
  standard input; stdin inputs cut to 0.1-12.35 million samples (spans ending
  short or just past a block); `--bias-guess`, `--normalize`, `--monitor`,
  `--audio-mode dual-mono`, WAV and standard output; Tape 22 as captured
  (its FLAC ends in lost sync); carrier and dropout reports unchanged; video
  `.tbc` serial and on 18 threads.
- Tests: 44 library and 15 CLI tests pass on nightly; stable builds the
  scalar fallback and passes too.

## Second round

**User request:** "See if it can be made any more faster, then merge into
master".

Measured on the user's workstation (Ryzen 9 5950X, 16 cores, 32 threads,
Windows 10, nightly Rust, `-C target-cpu=x86-64-v3`), since the Decode PC ran
other decodes all evening. What held the decode back there from 16 threads up
was memory traffic, not arithmetic: demodulation alone stopped scaling at
about 42 times real time, and the FLAC reader's one copying thread took 4.4 of
4.7 s.

10. cad476f Zero-phase filter: the wavefront's sections go down the vectors
    (section k in lane k / 3 of vector k % 3), so two of the three vectors take
    their input from the one before with no shuffle. One band-pass: 8.6 to
    about 6 ns a sample.
11. b66db2e hifi-decode: the crossings are counted by the decimator's impulse
    response. Eight integrator adds a sample became a compare (eight samples
    to a bit mask) and, for a pair that counts, eight adds from a table. Same
    integer sums in another order. One carrier, one block: 13.3 to 6.5 ms at
    10 MHz, 44 to 8.7 ms at 40 MHz.
12. 5efc511 hifi-decode: the backward pass of the band-pass hands its result
    to the discriminator and the power measurement 4096 samples at a time
    instead of storing a block of it; the forward pass stays in a workspace a
    thread keeps. One block: VHS 10 MHz 94 to 83 ms, VHS 40 MHz 280 to 245 ms,
    Beta 40 MHz 654 to 560 ms; demodulation alone on 32 threads 42 to about
    52 times real time.
13. 7424a9f FLAC input: a read of a block of RF (16 batches or more) reads the
    frames on the calling thread and decodes each batch straight into its
    place on up to 8 threads; video decoding keeps the pool. 16 and 32
    threads: 33 to 43 times real time.

Tape 22 x4 (164 s, 10 MHz 8-bit FLAC, `PAL_VHS`), best of two runs, output
byte-identical every time:

| Threads | 5a96303 | 7424a9f | CPU seconds |
|---|---|---|---|
| 1 | 4.0x | 5.9x | 57 to 43 |
| 4 | 15.0x | 21.4x | 63 to 47 |
| 8 | 24.9x | 33.7x | 74 to 62 |
| 16 | 31.3x | 44.0x | 110 to 86 |
| 32 | 30.3x | 46.6x | 112 to 94 |

Peak memory at 32 threads: 1.2 GB.

Decode PC, 36 threads at `nice 19` beside other decodes (master's binary
against 7424a9f, so only a rough guide): Tape 22 x4 FLAC 5.1x to 15.1x, u8
5.8x to 37.6x, Video8 0.8x to 5.4x, TVTA1 0.6x to 3.4x. Video decode of the
Video8 FLAC on an idle machine, nightly builds, 600 fields on 18 threads:
9.3 s on master, 8.7 s on 7424a9f.

Tried and dropped: copying the pool's batches on four threads (28.4 to 31.2
times real time; the copies only shared the same memory traffic), and keeping
the wavefront's state wholly in registers (slower on the 5950X).

Verification of 7424a9f against master's binary on the Decode PC (all at
`nice 19`): cuts of 0.1 to 12.3 million samples as u8 by standard input and
as FLAC (file and standard input; 1, 4 and 36 threads, including lengths
either side of the 1,048,576-sample threshold), stereo, dual-mono,
`--normalize`, WAV, `--auto-fine-tune`, `--bias-guess`, `--audio-mode sum`,
`--audio-rate 44100`, `--monitor` and standard output, the whole Tape 22 x4
(36 threads and 1, FLAC and u8), Tape 22 as captured, Video8 (also by standard
input) and TVTA1 SuperBeta: byte-identical, reports equal. The video `.tbc`,
serial and on 18 threads, equals that of master built with the same nightly
toolchain; master's stable and nightly builds differ from each other there by
one step in 10,742 of 287 million bytes (the SIMD paths the video decoder
already had), which the first comparison, against the stable build, showed as
a difference.
Tests: 49 library and 15 CLI on nightly, 47 and 15 on stable. Clippy on
stable is clean for the files changed; the nightly toolchain there has no
clippy.
## Notes

- The TVTA SuperBeta captures are 40 MHz; their FLAC header states 20 MHz,
  at which nothing decodes. Tape 22 decodes with `PAL_VHS`; it lacks its
  first carrier in 90 % of the capture (the tape).
- Left for later: the wavefront still runs at about 13 cycles a step against
  about 8 in theory; the forward pass of the band-pass is the memory traffic
  that remains (two carriers could share one pass over the RF); FLAC framing
  is one thread (symphonia, about 1 ns a sample).
