# HiFi-Decode thread scaling - Prompt Log

**Started:** 2026-12-28
**User request:** "Kill it, then begin speed optimization for using more
threads", then "continue do this autonomously".
**Branch:** `perf/hifi-threads` on master 8cc76e6, nine commits (not pushed).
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
| video decode, Video8 FLAC, 600 fields, `--mt-threads 18` | 40.8 s | 12.9 s (after 347f2bb) |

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

## Notes

- The TVTA SuperBeta captures are 40 MHz; their FLAC header states 20 MHz,
  at which nothing decodes. Tape 22 decodes with `PAL_VHS`; it lacks its
  first carrier in 90 % of the capture (the tape).
- Left for later: cheaper demodulation per thread (the wavefront runs at about
  17 cycles a step against about 8 in theory), the FLAC framing itself
  (symphonia, about 1 ns a sample), memory at high thread counts with
  40 MHz captures.
