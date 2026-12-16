"""Offline smoke test. All data, including the mountain, is synthetic."""

import datetime as dt
import json
import subprocess as sp
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "skills/ski-map-sync/scripts")
)
from prepare import probe
from ski import FF, main
from terrain import bounds


def demo(run):
    run.mkdir(parents=True, exist_ok=False)
    video = run / "bars.mp4"
    sp.run(
        FF
        + [
            "-f",
            "lavfi",
            "-i",
            "smptebars=size=3840x2160:rate=30000/1001",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo",
            "-t",
            "2",
            "-c:v",
            "libx264",
            "-threads",
            "4",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(video),
        ],
        check=True,
    )
    gpx = run / "synthetic.gpx"
    start = dt.datetime(2000, 1, 1, tzinfo=dt.UTC)
    points = []
    for i in range(40):
        date = (start + dt.timedelta(seconds=i)).isoformat()
        points.append(
            f'<trkpt lat="{i * 0.00005}" lon="0"><ele>{2200 - i}</ele><time>{date}</time><speed>{5 if i < 18 else 0}</speed></trkpt>'
        )
    gpx.write_text("<gpx><trk><trkseg>" + "".join(points) + "</trkseg></trk></gpx>")
    plan = {
        "gpx": str(gpx),
        "label": "DEMO",
        "terrain": str(run),
        "bounds": [-0.01, -0.015, 0.01, 0.015],
        "cameras": {"a": dict(probe(video), offset=15, tc_frames=0)},
        "cuts": [{"camera": "a", "in": 0, "duration": 1.8, "brake": [0.3, 1.2, 3]}],
    }
    left, t, r, b = bounds(plan)
    for i in range(left, r + 1):
        for j in range(t, b + 1):
            y, x = np.mgrid[:256, :256]
            z = 32768 + 2300 + (j - t) * 256 + y + (25 * np.sin(x / 20)).astype(int)
            Image.fromarray(
                np.stack([z // 256, z % 256, x * 0], axis=2).astype("uint8")
            ).save(run / f"{i}-{j}.png")
    config = run / "plan.json"
    config.write_text(json.dumps(plan, indent=2))
    sys.argv = ["ski.py", "render", str(config), str(run / "result")]
    main()
    result = probe(run / "result/highlights.mp4")
    assert abs(result["seconds"] - 1.8) < 0.05
    print("Verified 4K stereo output in", run / "result")


if __name__ == "__main__":
    demo(Path(sys.argv[1]).resolve())
