#!/usr/bin/env python3
"""Make a SYNTHETIC unstable CVBS capture from a clean one, to test line lock.

The clean capture is resampled along a wobbling time axis and degraded:

  wow   0.1 % speed wobble at 1.3 Hz, 0.02 % at 23 Hz, 20 ns rms line jitter
  vcr   wow, a timing step of up to +-1.5 us at each head switch (6.5 lines
        before line 0 of every field) and 38 dB of noise
  weak  vcr with 24 dB of noise and three noise-burst dropouts a field

The source must have a whole number of samples per line, as hacktv writes
(`-m pal -s 40000000`, `-m ntsc -s 40500000`): the line jitter is linear
between the source's sync edges, which a line-by-line time base corrector
can undo exactly, so what is left after a decode is the decoder's error.

The burst is warped with the sync, as on a source whose subcarrier holds to
its line rate. A recorder's colour, regenerated on its own crystal, is not
modelled.

Needs numpy, ffmpeg and ffprobe. The FLAC header's sample rate is taken as
kHz for MHz, as tape-decode reads it.

    hacktv -o - -t int16 -m pal -s 40000000 test:colourbars | head -c 480000000 \\
        | ffmpeg -f s16le -ar 40000 -ac 1 -i - -c:a flac clean.flac
    simulate_unstable_cvbs.py clean.flac vcr.flac vcr --field-samples 800000
"""

import argparse
import subprocess

import numpy as np

PRESETS = {
    "wow": dict(head_switch_us=0.0, snr_db=None, dropouts=0),
    "vcr": dict(head_switch_us=1.5, snr_db=38.0, dropouts=0),
    "weak": dict(head_switch_us=1.5, snr_db=24.0, dropouts=3),
}
CHUNK = 1 << 22


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source")
    parser.add_argument("output")
    parser.add_argument("preset", choices=PRESETS)
    parser.add_argument("--field-samples", type=float, required=True, help="samples per field of the source")
    parser.add_argument("--line0", type=float, default=0.0, help="sample of a field's line 0 in the source")
    parser.add_argument("--wow-scale", type=float, default=1.0, help="scale of the 1.3 Hz wobble")
    parser.add_argument("--jitter-ns", type=float, default=20.0, help="rms line jitter")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    preset = PRESETS[args.preset]
    rng = np.random.default_rng(args.seed)

    header_rate = int(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "stream=sample_rate", "-of", "csv=p=0", args.source]
        ).split()[0]
    )
    rate = header_rate * 1000.0
    source = np.frombuffer(
        subprocess.check_output(["ffmpeg", "-v", "error", "-i", args.source, "-f", "s16le", "-"]), dtype="<i2"
    ).astype(np.float32)
    count = len(source)
    field = args.field_samples
    line = field / (312.5 if field / rate > 0.018 else 262.5)
    fields = int(count / field) + 3

    head_offsets = rng.uniform(-preset["head_switch_us"], preset["head_switch_us"], fields) * rate / 1e6
    jitter = rng.normal(0, args.jitter_ns * 1e-9 * rate, int(count / line) + 4)
    low, high = np.percentile(source[::97], [0.5, 99.5])
    swing = high - low

    out = np.empty(count, dtype=np.float32)
    for start in range(0, count, CHUNK):
        n = np.arange(start, min(start + CHUNK, count), dtype=np.float64)
        warp = args.wow_scale * (0.001 * rate / (2 * np.pi * 1.3)) * np.sin(2 * np.pi * 1.3 * n / rate)
        warp += (0.0002 * rate / (2 * np.pi * 23.0)) * np.sin(2 * np.pi * 23.0 * n / rate)
        head_pass = np.floor((n - (args.line0 - 6.5 * line)) / field).astype(np.int64) + 1
        warp += head_offsets[np.clip(head_pass, 0, fields - 1)]
        # Line jitter with its knots on the source's sync edges.
        warp += np.interp((n + warp - args.line0) / line, np.arange(len(jitter)), jitter)
        position = np.clip(n + warp, 1, count - 3)
        index = np.floor(position).astype(np.int64)
        t = (position - index).astype(np.float32)
        p0, p1, p2, p3 = source[index - 1], source[index], source[index + 1], source[index + 2]
        # Catmull-Rom interpolation.
        out[start : start + len(n)] = p1 + 0.5 * t * (
            p2 - p0 + t * (2 * p0 - 5 * p1 + 4 * p2 - p3 + t * (3 * (p1 - p2) + p3 - p0))
        )

    if preset["snr_db"] is not None:
        sigma = 0.714 * swing / 10 ** (preset["snr_db"] / 20)
        for start in range(0, count, CHUNK):
            part = out[start : start + CHUNK]
            part += rng.normal(0, sigma, len(part)).astype(np.float32)
    blanking = low + 0.286 * swing
    for _ in range(preset["dropouts"] * int(count / field)):
        start = int(rng.uniform(0, count - 2000))
        length = int(rng.uniform(5, 30) * rate / 1e6)
        part = out[start : start + length]
        part[:] = blanking + rng.normal(0, 0.3 * swing, len(part))

    samples = np.clip(np.rint(out), -32768, 32767).astype("<i2")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar", str(header_rate), "-ac", "1", "-i", "-",
         "-c:a", "flac", "-compression_level", "3", args.output],
        input=samples.tobytes(),
        check=True,
    )
    print(f"{args.output}: SYNTHETIC {args.preset}, {int(count / field)} fields, {preset}")


if __name__ == "__main__":
    main()
