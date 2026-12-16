"""USGS 3DEP acquisition and per-shot digital elevation sampling."""

import json
from pathlib import Path
from urllib.parse import urlencode, urlparse
from urllib.request import urlopen

import numpy as np
from scipy.ndimage import gaussian_filter1d, map_coordinates


def fetch_usgs(box, folder):
    query = urlencode(
        {
            "datasets": "Digital Elevation Model (DEM) 1 meter",
            "bbox": ",".join(map(str, box)),
            "outputFormat": "JSON",
            "max": 12,
        }
    )
    with urlopen(
        "https://tnmaccess.nationalmap.gov/api/v1/products?" + query, timeout=45
    ) as response:
        results = json.load(response)
    if not results["items"] or results["total"] > 12:
        raise ValueError(
            "No 1 m coverage or too many products. Narrow bounds or use Terrarium."
        )
    for item in results["items"]:
        url = item["downloadURL"]
        parsed = urlparse(url)
        if (
            parsed.scheme != "https"
            or parsed.hostname != "prd-tnm.s3.amazonaws.com"
            or not parsed.path.lower().endswith(".tif")
        ):
            raise ValueError("Unexpected USGS asset URL")
        target = folder / Path(parsed.path).name
        size = int(item["sizeInBytes"])
        if target.exists() and target.stat().st_size == size:
            continue
        temp = target.with_suffix(".tif.part")
        print("Downloading", target.name, size, "bytes", flush=True)
        with urlopen(url, timeout=120) as response, temp.open("wb") as handle:
            while chunk := response.read(1024 * 1024):
                handle.write(chunk)
        if temp.stat().st_size != size:
            raise OSError("Incomplete GeoTIFF")
        temp.replace(target)


def local_surface(files, cx, cy):
    """Resample adjacent local rasters onto an 800 m grid with true north up."""
    import rasterio
    from rasterio.transform import from_origin
    from rasterio.warp import Resampling, reproject

    target = np.full((800, 800), np.nan, dtype="float32")
    crs = f"+proj=aeqd +lat_0={cy} +lon_0={cx} +datum=WGS84 +units=m"
    for path in files:
        with rasterio.open(Path(path).resolve()) as src:
            reproject(
                rasterio.band(src, 1),
                target,
                dst_transform=from_origin(-400, 400, 1, 1),
                dst_crs=crs,
                dst_nodata=np.nan,
                init_dest_nodata=False,
                resampling=Resampling.bilinear,
            )
        if np.isfinite(target).all():
            break

    def sample(east, north):
        z = map_coordinates(
            target, [399.5 - north, 399.5 + east], order=1, mode="constant", cval=np.nan
        )
        if not np.isfinite(z).all():
            raise ValueError(
                "Missing DEM coverage. Add adjacent tiles or select Terrarium."
            )
        return z

    return sample


def face_angle(sample, east, north):
    """Fit a plane to a 12 m radius. Reject rough terrain and smooth over 0.3 s at 20 Hz."""
    i, j = np.mgrid[-12:13, -12:13]
    inside = i * i + j * j <= 144
    a, b = i[inside], j[inside]
    z = sample(east[:, None] + a, north[:, None] + b)
    dx = z @ a / (a @ a)
    dy = z @ b / (b @ b)
    angle = np.degrees(np.arctan(np.hypot(dx, dy)))
    residual = np.std(z - dx[:, None] * a - dy[:, None] * b, axis=1)
    good = residual <= 1.35
    weight = gaussian_filter1d(good.astype(float), 6)
    filtered = gaussian_filter1d(np.where(good, angle, 0.0), 6) / np.maximum(
        weight, 1e-9
    )
    return np.where(good, filtered, np.nan)


def orientation(east, north):
    """Return sine/cosine for a fixed per-shot heading with a north-up fallback."""
    if np.hypot(east, north) < 3:
        return 0.0, 1.0
    angle = np.arctan2(east, north)
    return np.sin(angle), np.cos(angle)
