"""Bootstrap a private plan from explicit inputs. Never trust project file dates."""

import argparse
import json
import re
import subprocess as sp
from pathlib import Path

import numpy as np
from ski import FF, track


def timecode(value):
    h, m, s, f = map(int, re.split("[:;]", value))
    minutes = h * 60 + m
    return ((minutes * 60 + s) * 30 + f) - (
        2 * (minutes - minutes // 10) if ";" in value else 0
    )


def probe(file):
    result = sp.run(
        [FF[0], "-hide_banner", "-nostdin", "-i", str(file.resolve())],
        check=False,
        capture_output=True,
        text=True,
        errors="replace",
    ).stderr
    if not re.search(r"Video:.*3840x2160.*29\.97 fps", result) or not re.search(
        r"Audio:.*stereo", result
    ):
        raise ValueError(f"Expected 3840x2160, 29.97 fps, stereo: {file}")
    h, m, s = re.search(r"Duration: (\d+):(\d+):([0-9.]+)", result).groups()
    cam = {
        "file": str(file.resolve()),
        "seconds": 3600 * int(h) + 60 * int(m) + float(s),
    }
    match = re.search(r"timecode\s*:\s*(\d+:\d+:\d+[:;]\d+)", result)
    if match:
        cam["tc_frames"] = timecode(match[1])
    return cam


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run", type=Path)
    p.add_argument("gpx", type=Path)
    p.add_argument("videos", type=Path, nargs="+")
    args = p.parse_args()
    start, (_, _, _, x, y, _) = track(args.gpx)
    pad = 0.006 / max(0.15, np.cos(np.radians(y.mean())))
    box = np.round([x.min() - pad, y.min() - 0.012, x.max() + pad, y.max() + 0.012], 5)
    plan = {
        "gpx": str(args.gpx.resolve()),
        "terrain": str(args.run.resolve() / "terrain"),
        "bounds": box.tolist(),
        "cameras": {},
        "cuts": [],
    }
    for i, path in enumerate(args.videos):
        plan["cameras"][str(i)] = probe(path)
    args.run.mkdir(parents=True, exist_ok=False)
    (args.run / "plan.json").write_text(json.dumps(plan, indent=2))
    print("GPX origin", start.isoformat(), "plan", args.run / "plan.json")


if __name__ == "__main__":
    main()
