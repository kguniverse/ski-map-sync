"""Render local Terrarium height tiles and optional OSM pistes in a heading-up view."""

import datetime as dt
import subprocess as sp
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.request import Request, urlopen

import numpy as np
from elevation import face_angle, fetch_usgs, local_surface, orientation
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import map_coordinates


def tile(a, b):
    return (
        np.array([(a + 180) / 360, (1 - np.arcsinh(np.tan(np.radians(b))) / np.pi) / 2])
        * 16384
    )


def bounds(plan):
    w, s, e, n = plan["bounds"]
    if not -180 < w < e < 180 or not -80 < s < n < 80 or (e - w) * (n - s) > 0.01:
        raise ValueError("Use a small resort box in west,south,east,north order")
    left, top = tile(w, n).astype(int)
    right, bottom = tile(e, s).astype(int)
    if (right - left + 1) * (bottom - top + 1) > 36:
        raise ValueError("Split this region into smaller boxes")
    return left, top, right, bottom


def fetch(plan, folder):
    """Network use is isolated to this explicit command."""
    left, t, r, b = bounds(plan)
    folder.mkdir(parents=True, exist_ok=True)

    def download(url, path):
        if path.exists():
            return
        with urlopen(
            Request(
                url,
                headers={
                    "User-Agent": "ski-map-sync/1.0 (github.com/kguniverse/ski-map-sync)"
                },
            ),
            timeout=45,
        ) as response:
            payload = response.read()
        path.write_bytes(payload)

    if plan.get("dem") == "usgs":
        if not plan.get("geotiffs"):
            fetch_usgs(plan["bounds"], folder)
    elif plan.get("dem", "terrarium") == "terrarium":
        for i in range(left, r + 1):
            for j in range(t, b + 1):
                download(
                    f"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/14/{i}/{j}.png",
                    folder / f"{i}-{j}.png",
                )
    else:
        raise ValueError("Choose usgs or terrarium")
    if plan.get("trails", True):
        download(
            "https://api.openstreetmap.org/api/0.6/map?bbox="
            + ",".join(map(str, plan["bounds"])),
            folder / "mountain.osm",
        )


def brake_model(brake, duration):
    """Map local elapsed time to GPX time with a visually measured stop."""
    if brake is None:
        return lambda z: z, lambda z, s: s
    begin, stop, end = brake
    if not 0 <= begin < stop <= duration or end < stop:
        raise ValueError(
            "brake requires [last moving sample, visible stop, first zero sample]"
        )

    def corrected(z):
        frac = np.clip((z - begin) / (stop - begin), 0, 1)
        return np.where(z < begin, z, begin + (end - begin) * (1 - (1 - frac) ** 2))

    def speed(z, initial):
        return initial * max(0, 1 - (z - begin) / (stop - begin))

    return corrected, speed


def render(plan, start, data, shots, out, ff, fps):
    t, v, h, x, y, _c = data

    def clock(seconds):
        return (start + dt.timedelta(seconds=float(seconds))).strftime("%H:%M:%S")

    folder = Path(plan["terrain"])
    left, top, right, bottom = bounds(plan)
    meters_lon = 111320 * np.cos(np.radians(np.mean(y)))

    def read(i, j):
        a = np.array(Image.open(folder / f"{i}-{j}.png")).astype(float)
        return a[:, :, 0] * 256 + a[:, :, 1] + a[:, :, 2] / 256 - 32768

    usgs = plan.get("dem") == "usgs"
    if usgs:
        files = plan.get("geotiffs") or sorted(folder.glob("USGS_1M_*.tif"))
        if not files:
            raise ValueError("Missing 3DEP tiles. Run fetch or supply geotiffs.")
    elif plan.get("dem", "terrarium") == "terrarium":
        dem = np.block(
            [
                [read(i, j) for i in range(left, right + 1)]
                for j in range(top, bottom + 1)
            ]
        )
    else:
        raise ValueError("Choose usgs or terrarium")
    osm = (
        ET.parse(folder / "mountain.osm")
        if plan.get("trails", True) and (folder / "mountain.osm").exists()
        else ET.Element("osm")
    )
    nodes = {
        a.get("id"): (float(a.get("lon")), float(a.get("lat")))
        for a in osm.findall("node")
    }
    ways = []
    for w in osm.findall("way"):
        tags = {a.get("k"): a.get("v") for a in w.findall("tag")}
        if "piste:type" in tags or "aerialway" in tags:
            ways.append(
                (
                    "aerialway" in tags,
                    np.array([nodes[a.get("ref")] for a in w.findall("nd")]),
                )
            )

    def alt(lon, lat):
        a, b = tile(lon, lat)
        return map_coordinates(
            dem,
            [(b - top) * 256 - 0.5, (a - left) * 256 - 0.5],
            order=1,
            mode="nearest",
        )

    def build(u, dur, brake):
        mid = u + dur / 2
        cx = np.interp(mid, t, x)
        cy = np.interp(mid, t, y)
        tx, ty = tile(cx, cy)
        if not left <= tx < right + 1 or not top <= ty < bottom + 1:
            raise ValueError("Clip outside terrain")
        from functools import lru_cache

        from scipy.ndimage import gaussian_filter

        correct, slow = brake_model(brake, dur)

        def corrected(times):
            return u + correct(times - u)

        def offset(times):
            q = corrected(times)
            return (np.interp(q, t, x) - cx) * meters_lon, (
                np.interp(q, t, y) - cy
            ) * 111000

        if usgs:
            sample = local_surface(files, cx, cy)
        else:

            def sample(east, north):
                return alt(cx + east / meters_lon, cy + north / 111000)

        ts = np.arange(u, u + dur + 0.1, 0.05)
        east, north = offset(ts)
        angles = face_angle(sample, east, north)
        sn, cs = orientation(east[-1] - east[0], north[-1] - north[0])
        scale = 1.48

        def proj(lon, lat):
            e = (lon - cx) * meters_lon
            n = (lat - cy) * 111000
            return 360 + (e * cs - n * sn) * scale, 336 - (e * sn + n * cs) * scale

        yy, xx = np.mgrid[0:660, 0:720]
        rightward = (xx - 360) / scale
        forward = (336 - yy) / scale
        H = sample(rightward * cs + forward * sn, -rightward * sn + forward * cs)
        H = gaussian_filter(H, 1.95)
        gy, gx = np.gradient(H * scale)
        light = np.clip(
            0.54
            + (0.79 * gx + 0.52 * gy) / np.sqrt(1 + gx**2 + gy**2)
            + 0.0013 * (H - H[336, 360])
            + 0.08 * (H - gaussian_filter(H, 10)),
            0,
            1,
        )
        colors = np.stack(
            [
                np.interp(light, [0, 0.36, 0.68, 1], ch)
                for ch in [[27, 85, 172, 255], [53, 120, 201, 250], [81, 156, 223, 238]]
            ],
            axis=2,
        )
        colors -= (
            np.exp(-((np.minimum(H % 10, 10 - H % 10) / 0.32) ** 2))[:, :, None] * 35
        )
        colors += np.random.default_rng(17).normal(0, 1, H.shape)[:, :, None]
        area = Image.fromarray(np.clip(colors, 0, 255).astype("uint8"))
        a = ImageDraw.Draw(area, "RGBA")
        for lift, line in ways:
            if abs(line[:, 0] - cx).min() > 0.009 or abs(line[:, 1] - cy).min() > 0.014:
                continue
            p, q = proj(*line.T)
            points = list(zip(p, q))
            a.line(
                points,
                (13, 31, 54, 255) if lift else (242, 252, 255, 132),
                5 if lift else 6,
                joint="curve",
            )
            if lift:
                for i, j in points:
                    a.ellipse((i - 4, j - 4, i + 4, j + 4), "#193852")

        def route(times):
            times = corrected(times)
            p, q = proj(np.interp(times, t, x), np.interp(times, t, y))
            return list(zip(p, q))

        track = route(np.arange(u - 23, u + dur + 23, 0.2))
        a.line(track, "#1c3b53", 15, joint="curve")
        a.line(track, "white", 8, joint="curve")

        @lru_cache(None)
        def font(sz, idx):
            if plan.get("font"):
                return ImageFont.truetype(plan["font"], sz)
            if Path("/System/Library/Fonts/Avenir Next.ttc").exists():
                return ImageFont.truetype(
                    "/System/Library/Fonts/Avenir Next.ttc", sz, index=idx
                )
            try:
                return ImageFont.truetype("DejaVuSans-Bold.ttf", sz)
            except OSError:
                return ImageFont.load_default(size=sz)

        def txt(d, x0, y0, s, size, col="white", anchor="lm", idx=0):
            d.text((x0, y0), s, font=font(size, idx), fill=col, anchor=anchor)

        cover = Image.new("RGBA", (720, 820), (8, 22, 37, 248))
        alpha = np.interp(
            np.arange(820), [0, 64, 165, 490, 628, 819], [243, 191, 0, 0, 247, 247]
        )
        cover.putalpha(
            Image.fromarray(np.repeat(alpha[:, None], 720, axis=1).astype("uint8"))
        )
        d = ImageDraw.Draw(cover)
        amber = "#ffad55"
        d.polygon(
            [
                (32, 73),
                (65, 22),
                (78, 44),
                (90, 30),
                (119, 73),
                (85, 55),
                (73, 64),
                (63, 47),
            ],
            amber,
        )
        txt(d, 136, 54, plan.get("label", "ALPINE")[:12], 38)
        txt(
            d,
            360,
            776,
            ("© OpenStreetMap contributors  ·  " if ways else "")
            + ("USGS 3DEP" if usgs else "Mapzen"),
            27,
            "#b8cada",
            "mm",
            5,
        )
        d.line((38, 544, 112, 544), "white", 4)
        for x0 in (38, 112):
            d.line((x0, 535, x0, 549), "white", 4)
        txt(d, 75, 569, "50 m", 25, "white", "mm")
        for xc, title in [(128, "KM/H"), (360, "SLOPE"), (592, "ALT  ·  M")]:
            txt(d, xc, 702, title, 31, amber, "mm", 2)
        for xc in (245, 475):
            d.line((xc, 610, xc, 715), "#526f86", 2)
        d.line((38, 743, 682, 743), "#445563", 2)
        d.ellipse((604, 108, 688, 192), (9, 32, 51, 198), outline="#dae9ee", width=2)
        txt(d, 646, 135, "N", 27, "white", "mm")
        d.polygon(
            [
                (646 - r * sn + a * cs, 164 - r * cs - a * sn)
                for r, a in [(15, 0), (-10, -11), (-6, 0), (-10, 11)]
            ],
            amber,
        )
        mask = Image.new("L", (720, 820))
        ImageDraw.Draw(mask).rounded_rectangle((1, 1, 718, 818), 52, 255)

        def frame(z):
            im = Image.new("RGBA", (720, 820), (8, 22, 37, 0))
            im.paste(area, (0, 0))
            a = ImageDraw.Draw(im)
            path = route(np.linspace(u - 22, z, 160))
            a.line(path, "#63290f", 20, joint="curve")
            a.line(path, "#ff651d", 13, joint="curve")
            i, j = path[-1]
            for r, col in [(30, "#173348"), (26, "white"), (18, "#ff5814")]:
                a.ellipse((i - r, j - r, i + r, j + r), col)
            im.alpha_composite(cover)
            d = ImageDraw.Draw(im)
            txt(d, 679, 53, clock(z), 39, "white", "rm", 2)
            speed = np.interp(z, t, v)
            if brake and z - u >= brake[0]:
                speed = slow(z - u, np.interp(u + brake[0], t, v))
            angle = np.interp(z, ts, angles) if speed > 1.2 else np.nan
            txt(d, 128, 636, f"{speed * 3.6:.1f}", 70, "white", "mm")
            txt(
                d,
                360,
                636,
                f"{round(angle)}°" if np.isfinite(angle) else "—",
                72,
                "white",
                "mm",
            )
            txt(
                d,
                592,
                636,
                str(round(np.interp(corrected(z), t, h))),
                70,
                "white",
                "mm",
            )
            d.rounded_rectangle((1, 1, 718, 818), 52, outline="#bed0dc", width=2)
            im.putalpha(mask)
            return im

        return frame

    proc = sp.Popen(
        ff
        + [
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgba",
            "-s",
            "720x820",
            "-r",
            "30000/1001",
            "-i",
            "-",
            "-c:v",
            "prores_ks",
            "-profile:v",
            "4",
            "-qscale:v",
            "12",
            "-pix_fmt",
            "yuva444p10le",
            str(out / "map.mov"),
        ],
        stdin=sp.PIPE,
    )
    try:
        for _, _, count, u, brake in shots:
            make = build(u, count / fps, brake)
            for i in range(count):
                proc.stdin.write(make(u + i / fps).tobytes())
    finally:
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("ProRes encoding failed")
