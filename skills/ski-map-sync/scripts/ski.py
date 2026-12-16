# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy>=2,<3", "scipy>=1.13,<2", "pillow>=11,<14", "imageio-ffmpeg>=0.6,<1", "rasterio>=1.4,<2"]
# ///
"""Local processing for the ski-map-sync agent skill."""

import argparse
import datetime as dt
import json
import subprocess as sp
import xml.etree.ElementTree as ET
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import gaussian_filter1d as smooth

FPS = 30000 / 1001
FF = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-n"]


def track(file):
    rows = {}
    for p in ET.parse(file).findall(".//{*}trkpt"):
        time = dt.datetime.fromisoformat(p.findtext("{*}time"))
        if not time.tzinfo:
            raise ValueError("GPX timestamps need timezone offsets")
        rows[time] = [
            float(p.findtext(".//{*}speed", "nan")),
            float(p.findtext("{*}ele")),
            float(p.get("lon")),
            float(p.get("lat")),
            float(p.findtext(".//{*}course", "nan")),
        ]
    if not rows:
        raise ValueError("No GPX trackpoints")
    start = min(rows)
    data = np.array([[(k - start).total_seconds(), *rows[k]] for k in sorted(rows)]).T
    if len(rows) < 2 or data[0, -1] > 86400:
        raise ValueError("Use one day of Slopes Raw GPS Data")
    t, v, _h, x, y, _c = data
    missing = ~np.isfinite(v)
    if missing.any():
        dx = np.diff(x) * 111320 * np.cos(np.radians(y[:-1]))
        dy = np.diff(y) * 111000
        estimate = np.hypot(dx, dy) / np.diff(t)
        v[missing] = np.r_[estimate, estimate[-1]][missing]
        print("Estimated speed from positions at", missing.sum(), "samples")
    return start, data


def sensor(path):
    """HERO12 layout with one GPMF sample per chunk and 64-bit offsets."""
    with path.open("rb") as f:
        f.seek(max(0, path.stat().st_size - 8000000))
        a = f.read()
        if b"gpmd" not in a or b"co64" not in a[a.index(b"gpmd") :]:
            raise ValueError("Unsupported GPMF layout. Use manual offset.")
        i = a.index(b"co64", a.index(b"gpmd"))
        offsets = np.frombuffer(a, ">u8", int.from_bytes(a[i + 8 : i + 12]), i + 12)
        rows = []
        for pos in offsets:
            f.seek(int(pos))
            b = f.read(16000)

            def vec(key, b=b):
                j = b.index(key) + 8
                return (
                    np.frombuffer(b, ">i2", 3 * int.from_bytes(b[j - 2 : j]), j)
                    .reshape(-1, 3)
                    .astype(float)
                )

            acc = vec(b"ACCLs")
            rows.append(
                [
                    np.linalg.norm(acc, axis=1).std(),
                    *acc.mean(axis=0),
                    *vec(b"GYROs").mean(axis=0),
                ]
            )
    a = np.array(rows)
    yaw = (smooth(a[:, 1:4], 3, axis=0) * a[:, 4:]).sum(axis=1)
    return a[:, 0], yaw


def align(data, motion, yaw):
    t, v, h, _, _, c = data
    s = np.arange(int(t[-1]) + 1)
    near = np.searchsorted(t, s)
    speed = np.interp(s, t, v)
    speed[np.minimum(abs(s - t[near]), abs(s - t[near - 1])) > 6] = 0

    def norm(a):
        a = smooth(a, 2)
        if a.std() < 1e-6:
            raise ValueError("Insufficient motion contrast")
        return (a - a.mean()) / a.std()

    m = norm(np.log(np.maximum(motion, 0.01)))
    if len(m) > len(s):
        raise ValueError("Camera recording longer than GPX. Align manually.")
    downhill = np.gradient(smooth(np.interp(s, t, h), 8)) < -0.22
    score = np.correlate(norm(speed * downhill), m) / len(m)
    grid = np.arange(len(yaw) + 1) * 1.001
    integral = np.r_[0, yaw.cumsum()]
    for _ in range(3):
        k = int(score.argmax())
        if not np.isfinite(score[k]):
            break
        ix = np.where(
            (v[1:] > 3)
            & (v[:-1] > 3)
            & (np.diff(t) < 6)
            & (t[:-1] > k)
            & (t[1:] < k + len(yaw))
            & np.isfinite(np.diff(c))
        )[0]

        def refine(ids, k=k):
            if len(ids) < 8:
                return None
            turns = (np.diff(c)[ids] + 180) % 360 - 180
            pairs = []
            for j in range(k - 15, k + 16):
                rotation = np.diff(np.interp(t - j, grid, integral))[ids]
                if min(turns.std(), rotation.std()) > 0:
                    pairs.append((abs(np.corrcoef(rotation, turns)[0, 1]), j))
            if not pairs:
                return None
            r, j = max(pairs)
            return {"offset": j, "correlation": round(float(r), 3)}

        yield {
            "coarse": k,
            "motion_score": round(float(score[k]), 3),
            "turns": refine(ix),
            "thirds": [refine(a) for a in np.array_split(ix, 3)],
        }
        score[max(k - 65, 0) : k + 66] = -np.inf


def inspect(plan, folder):
    start, data = track(plan["gpx"])
    t, v, h, *_ = data
    print("GPX origin", start.isoformat())
    for key, cam in plan["cameras"].items():
        try:
            print(
                key, json.dumps(list(align(data, *sensor(Path(cam["file"])))), indent=2)
            )
        except (ValueError, IndexError, OverflowError) as e:
            print(key, "Manual sync needed:", e)
    # Rank non-overlapping windows. The agent reviews the photographs.
    for key, cam in plan["cameras"].items():
        if "offset" not in cam:
            continue
        candidates = []
        for j in range(0, int(cam["seconds"]) - 9, 10):
            a = cam["offset"] + j
            ids = (t >= a) & (t <= a + 10)
            if ids.sum() < 3:
                continue
            drop = h[ids][0] - h[ids][-1]
            if drop >= 0:
                candidates.append((v[ids].mean() + 0.15 * drop, j))
        grid = Image.new("RGB", (1280, 1260))
        for i, (_, j) in enumerate(sorted(candidates, reverse=True)[:24]):
            pic = folder / f"cam-{list(plan['cameras']).index(key)}-{j}.jpg"
            sp.run(
                FF
                + [
                    "-ss",
                    str(j + 5),
                    "-i",
                    cam["file"],
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=320:180",
                    str(pic),
                ],
                check=True,
            )
            x = i % 4 * 320
            y = i // 4 * 210
            grid.paste(Image.open(pic), (x, y))
            ImageDraw.Draw(grid).text(
                (x + 6, y + 181), f"{key}   {j}-{j + 10}s", font_size=18
            )
        grid.save(folder / f"sheet-{list(plan['cameras']).index(key)}.jpg", quality=90)


def cuts(plan, data):
    for cut in plan["cuts"]:
        cam = plan["cameras"][cut["camera"]]
        j = round(cut["in"] * FPS)
        f = round(cut["duration"] * FPS)
        u = cam["offset"] + j / FPS
        if (
            j < 0
            or f < 1
            or (j + f) / FPS > cam["seconds"] + 0.001
            or u < 0
            or u + f / FPS > data[0, -1]
        ):
            raise ValueError(f"Cut outside coverage: {cut}")
        yield cam, j, f, u, cut.get("brake")


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("action", choices=["inspect", "render", "fetch", "moments"])
    cli.add_argument(
        "plan", type=Path, help="plan JSON or existing 29.97 fps MP4 for moments"
    )
    cli.add_argument("--start", type=float, help="start in edited seconds for moments")
    cli.add_argument("folder", type=Path)
    cli.add_argument("--xml-only", action="store_true", help="Skip the flattened MP4")
    args = cli.parse_args()
    from output import moments

    if args.action == "moments":
        if args.start is None or args.xml_only:
            cli.error("moments requires --start SECONDS and a master MP4")
        folder = args.folder.resolve()
        folder.mkdir(parents=True, exist_ok=True)
        moments(args.plan.resolve(), folder / "moments-30s.mp4", args.start, FF)
        return
    if args.start is not None:
        cli.error("--start applies to moments only")
    plan = json.loads(args.plan.read_text())
    folder = args.folder.resolve()
    if args.action == "fetch":
        from terrain import fetch

        fetch(plan, folder)
        return
    folder.mkdir(parents=True, exist_ok=False)
    if args.action == "inspect":
        return inspect(plan, folder)
    start, data = track(plan["gpx"])
    shots = list(cuts(plan, data))
    if not shots:
        raise ValueError("No cuts")
    from output import export, timeline
    from terrain import render

    render(plan, start, data, shots, folder, FF, FPS)
    timeline(plan, shots, folder)
    if not args.xml_only:
        export(shots, folder, FF, FPS)
        if "moments_start" in plan:
            moments(
                folder / "highlights.mp4",
                folder / "moments-30s.mp4",
                plan["moments_start"],
                FF,
            )


if __name__ == "__main__":
    main()
