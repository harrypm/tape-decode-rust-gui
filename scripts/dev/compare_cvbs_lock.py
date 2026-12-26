#!/usr/bin/env python3
"""Score tape-decode builds on simulated unstable CVBS captures.

Each build decodes the clean capture and every capture made from it by
simulate_unstable_cvbs.py. Reported per capture: fields, decode faults,
duplicated fields, fields whose order differs from the clean decode's,
syncConf counts, and the picture's RMS error in IRE against the same build's
decode of the clean capture, over the picture rows and columns.

    compare_cvbs_lock.py PAL_CVBS clean.flac wow.flac,vcr.flac,weak.flac build_a build_b
"""

import argparse
import collections
import json
import os
import subprocess
import tempfile

import numpy as np


def decode(build, profile, capture, out, extra):
    for path in (out, out + ".json"):
        if os.path.exists(path):
            os.remove(path)
    run = subprocess.run(
        [build, "decode", "--profile", profile, "--input-format", "flac", "--overwrite", "--mt-threads", "6",
         "--luma-out", out, "--metadata-out", out + ".json", *extra, capture],
        capture_output=True,
        text=True,
    )
    if not os.path.exists(out + ".json"):
        raise SystemExit(f"{build} failed on {capture}: {run.stderr.strip().splitlines()[-1]}")
    metadata = json.load(open(out + ".json"))
    parameters = metadata["videoParameters"]
    picture = np.memmap(out, dtype="<u2", mode="r").reshape(-1, parameters["fieldHeight"], parameters["fieldWidth"])
    return metadata["fields"], picture, parameters


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("profile")
    parser.add_argument("clean")
    parser.add_argument("simulated", help="comma-separated captures")
    parser.add_argument("builds", nargs="+")
    parser.add_argument("--option", action="append", default=[], help="extra decode option, repeatable")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as work:
        for build in args.builds:
            clean_fields, clean, parameters = decode(build, args.profile, args.clean, f"{work}/clean.tbc", args.option)
            ire = (parameters["white16bIre"] - parameters["black16bIre"]) / 100.0
            print(f"== {os.path.basename(build)}: clean {len(clean_fields)} fields")
            for capture in args.simulated.split(","):
                fields, picture, _ = decode(build, args.profile, capture, f"{work}/sim.tbc", args.option)
                confidence = dict(sorted(collections.Counter(f.get("syncConf", 100) for f in fields).items()))
                faults = sum(1 for f in fields if f.get("decodeFaults"))
                duplicated = sum(1 for f in fields if f.get("isDuplicateField"))
                count = min(len(fields), len(clean_fields))
                order = sum(1 for i in range(count) if fields[i]["isFirstField"] != clean_fields[i]["isFirstField"])
                rows = picture.shape[1]
                errors = []
                for i in range(2, count - 2):
                    error = (picture[i, 30 : rows - 12, 150:-30].astype(np.float32) - clean[i, 30 : rows - 12, 150:-30]) / ire
                    errors.append(np.sqrt((error * error).mean(axis=1)))
                errors = np.array(errors)
                per_field = np.sqrt((errors**2).mean(axis=1))
                print(
                    f"   {os.path.basename(capture):28s} fields {len(fields):4d} faults {faults:3d} duplicated {duplicated:3d}"
                    f" order differs {order:3d} syncConf {confidence} | RMS error IRE: median field {np.median(per_field):6.3f}"
                    f" p95 {np.percentile(per_field, 95):6.3f} worst {per_field.max():6.2f} | lines over 5 IRE {100 * (errors > 5).mean():.3f}%"
                )


if __name__ == "__main__":
    main()
