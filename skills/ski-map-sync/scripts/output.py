"""Use an FCPXML metadata reference for exact source timecodes."""

import subprocess as sp
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from urllib.parse import unquote, urlparse


def tc(frames):
    return f"{frames * 1001}/30000s"


def timeline(plan, shots, folder):
    root = ET.Element("fcpxml", version="1.13")
    add = ET.SubElement
    resources = add(root, "resources")
    for key, w, h in [("r1", 3840, 2160), ("r2", 720, 820)]:
        add(
            resources,
            "format",
            id=key,
            width=str(w),
            height=str(h),
            frameDuration=tc(1),
            colorSpace="1-1-1 (Rec. 709)",
        )
    total = sum(row[2] for row in shots)

    def asset(ref, path, start, length, video=False):
        a = add(
            resources,
            "asset",
            id=ref,
            name=path.stem,
            start=start,
            duration=length,
            format="r1" if video else "r2",
            hasVideo="1",
            videoSources="1",
        )
        if video:
            a.attrib.update(
                hasAudio="1", audioSources="1", audioChannels="2", audioRate="48000"
            )
        add(a, "media-rep", kind="original-media", src=path.resolve().as_uri())

    asset("r3", folder / "map.mov", "0s", tc(total))
    metadata = {}
    if plan.get("reference"):
        path = Path(plan["reference"])
        for a in ET.parse(path / "Info.fcpxml" if path.is_dir() else path).findall(
            ".//asset"
        ):
            for m in a.findall("media-rep"):
                file = Path(unquote(urlparse(m.get("src", "")).path))
                if m.get("kind") == "original-media":
                    metadata[file.resolve()] = a
    seq = add(
        add(root, "project", name=plan.get("title", "Alpine highlights")),
        "sequence",
        format="r1",
        duration=tc(total),
        tcStart="0s",
        tcFormat="DF",
        audioLayout="stereo",
        audioRate="48k",
    )
    spine = add(seq, "spine")
    used = {}
    off = 0
    for cam, j, count, _, _ in shots:
        path = Path(cam["file"]).resolve()
        if path not in used:
            ref = f"r{4 + len(used)}"
            if path in metadata:
                item = metadata[path]
                start = item.get("start", "0s")
                length = item.get("duration")
            else:
                if "tc_frames" not in cam:
                    print("Warning: assuming zero source timecode for", path.name)
                start = tc(cam.get("tc_frames", 0))
                length = tc(round(cam["seconds"] * 30000 / 1001))
            asset(ref, path, start, length, True)
            used[path] = (ref, round(Fraction(start[:-1]) * 30000 / 1001))
        ref, first = used[path]
        clip = add(
            spine,
            "asset-clip",
            name=path.stem,
            ref=ref,
            offset=tc(off),
            start=tc(first + j),
            duration=tc(count),
            tcFormat="DF",
            audioRole="dialogue",
        )
        panel = add(
            clip,
            "asset-clip",
            name="Terrain",
            ref="r3",
            offset=tc(first + j),
            start=tc(off),
            duration=tc(count),
            lane="1",
        )
        add(panel, "adjust-conform", type="fit")
        add(
            panel,
            "adjust-transform",
            scale="0.37963 0.37963",
            position="68.333333 27.12963",
        )
        off += count
    ET.indent(root)
    (folder / "edit.fcpxml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'
        + ET.tostring(root, encoding="unicode")
    )


def export(shots, out, ff, fps):
    args = []
    filters = []
    join = ""
    for i, (cam, j, count, _, _) in enumerate(shots):
        dur = count / fps
        args += [
            "-ss",
            str(max(0, j / fps - 0.00001)),
            "-t",
            str(dur),
            "-i",
            cam["file"],
        ]
        fade = min(0.075, dur / 2)
        filters += [
            f"[{i}:v]trim=end_frame={count},setpts=PTS-STARTPTS[v{i}]",
            f"[{i}:a]aresample=48000,apad,atrim=end_sample={round(dur * 48000)},asetpts=PTS-STARTPTS,highpass=f=95,afade=t=in:d={fade},afade=t=out:st={dur - fade}:d={fade}[a{i}]",
        ]
        join += f"[v{i}][a{i}]"
    n = len(shots)
    filters += [
        join + f"concat=n={n}:v=1:a=1[raw][audio]",
        "[raw]settb=1001/30000,setpts=N,scale=3840:2160:out_range=tv,format=yuv420p[base]",
        f"[{n}:v]format=yuva420p[hud]",
        "[base][hud]overlay=3036:84:shortest=1[final]",
    ]
    sp.run(
        ff
        + args
        + [
            "-i",
            str(out / "map.mov"),
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[final]",
            "-map",
            "[audio]",
            "-r",
            "30000/1001",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "256k",
            "-movflags",
            "+faststart",
            str(out / "highlights.mp4"),
        ],
        check=True,
    )


def moments(source, target, start, ff):
    """Export a continuous 900-frame section from the 29.97 fps master at 30 fps."""
    import math
    import tempfile

    if not math.isfinite(start) or start < 0:
        raise ValueError("Expected a nonnegative start in seconds")
    if target.exists():
        raise FileExistsError(target)
    start_frame = round(start * 30000 / 1001)
    graph = (
        "[0:v]trim=end_frame=900,settb=1/30,setpts=N,scale=1920:1080:flags=lanczos,fade=t=out:st=29.6:d=0.4[v];"
        "[0:a]atrim=duration=30.03,asetpts=PTS-STARTPTS,atempo=1.001,apad,atrim=duration=30,afade=t=in:d=0.1,afade=t=out:st=29.55:d=0.45[a]"
    )
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        dest = Path(tmp) / "moments.mp4"
        result = sp.run(
            ff
            + [
                "-progress",
                "pipe:1",
                "-nostats",
                "-ss",
                str(start_frame * 1001 / 30000),
                "-i",
                str(source),
                "-filter_complex",
                graph,
                "-map",
                "[v]",
                "-map",
                "[a]",
                "-r",
                "30",
                "-t",
                "30",
                "-c:v",
                "libx264",
                "-threads",
                "6",
                "-preset",
                "veryfast",
                "-profile:v",
                "high",
                "-pix_fmt",
                "yuv420p",
                "-b:v",
                "6800k",
                "-maxrate",
                "8500k",
                "-bufsize",
                "14M",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-movflags",
                "+faststart",
                str(dest),
            ],
            stdout=sp.PIPE,
            text=True,
            check=True,
        )
        frames = [
            int(s.split("=")[1])
            for s in result.stdout.splitlines()
            if s.startswith("frame=")
        ]
        if not frames or frames[-1] != 900:
            raise ValueError(
                "Select an earlier start. The master needs 900 remaining frames (30.03 s)."
            )
        dest.rename(target)
