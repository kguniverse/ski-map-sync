import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "skills/ski-map-sync/scripts")
)
from output import timeline
from prepare import timecode
from ski import cuts, track
from terrain import bounds, brake_model


class Workflow(unittest.TestCase):
    def test_stop(self):
        correct, speed = brake_model([2, 4, 8], 6)
        self.assertAlmostEqual(speed(3, 4), 2)
        self.assertEqual(speed(5, 4), 0)
        np.testing.assert_allclose(correct(np.array([1, 2, 4, 5])), [1, 2, 8, 8])
        with self.assertRaises(ValueError):
            brake_model([2, 1, 7], 6)

    def test_drop_frame(self):
        self.assertEqual(timecode("00:10:00;00"), 17982)
        self.assertEqual(timecode("00:10:00:00"), 18000)

    def test_extent(self):
        with self.assertRaises(ValueError):
            bounds({"bounds": [-50, 1, 30, 3]})

    def test_gpxtime(self):
        with tempfile.TemporaryDirectory() as s:
            p = Path(s) / "test.gpx"
            p.write_text(
                "<gpx>"
                + "".join(
                    f'<trkpt lat="0" lon="0"><time>2000-01-01T01:00:0{i}+01:00</time><ele>10</ele></trkpt>'
                    for i in [2, 0, 2]
                )
                + "</gpx>"
            )
            _, data = track(p)
            np.testing.assert_equal(data[0], [0, 2])
            np.testing.assert_equal(data[1], [0, 0])

    def test_timeline(self):
        with tempfile.TemporaryDirectory() as s:
            p = Path(s)
            cam = {
                "file": str(p / "a & b.mp4"),
                "seconds": 20,
                "offset": 3,
                "tc_frames": 100,
            }
            plan = {
                "cameras": {"c": cam},
                "cuts": [{"camera": "c", "in": 1, "duration": 2}] * 2,
            }
            shots = list(cuts(plan, np.array([[0, 30]])))
            timeline(plan, shots, p)
            root = ET.parse(p / "edit.fcpxml")
            clips = root.findall(".//spine/asset-clip")
            self.assertEqual(len(clips), 2)
            self.assertEqual(clips[0].get("start"), "130130/30000s")
            self.assertEqual(
                clips[1].get("offset"), clips[1].find("asset-clip").get("start")
            )
            with self.assertRaises(ValueError):
                list(cuts(plan, np.array([[0, 4]])))

    def test_face_vs_traverse(self):
        from elevation import face_angle

        # A flat traverse across a 30 degree face must still display 30 degrees.
        east = np.arange(50.0)
        north = np.zeros_like(east)
        result = face_angle(lambda x, y: 1000 + y / np.sqrt(3), east, north)
        np.testing.assert_allclose(result, 30, atol=0.001)

    def test_rough_ground(self):
        from elevation import face_angle

        origin = np.zeros(20)
        self.assertTrue(
            np.isnan(face_angle(lambda x, y: 20 * (x > 0), origin, origin)).all()
        )

    def test_heading(self):
        from elevation import orientation

        for e, n in [(0, 0), (0, 100), (50, 20), (-10, -10), (10, 0)]:
            sn, cs = orientation(e, n)
            self.assertAlmostEqual(e * cs - n * sn, 0)
            self.assertAlmostEqual(e * sn + n * cs, np.hypot(e, n))
        self.assertEqual(orientation(0, 0), (0, 1))

    def test_local_tiles(self):
        import rasterio
        from elevation import local_surface

        with tempfile.TemporaryDirectory() as root:
            files = []
            for start, height in [(-400, 1100), (0, 1200)]:
                path = Path(root) / f"tile{height}.tif"
                with rasterio.open(
                    path,
                    "w",
                    driver="GTiff",
                    width=400,
                    height=800,
                    count=1,
                    dtype="float32",
                    crs="+proj=aeqd +lat_0=0 +lon_0=0 +datum=WGS84 +units=m",
                    transform=rasterio.transform.from_origin(start, 400, 1, 1),
                ) as dest:
                    dest.write(np.full((800, 400), height, dtype="float32"), 1)
                files.append(path)
            sample = local_surface(files, 0, 0)
            np.testing.assert_allclose(
                sample(np.array([-100.0, 100.0]), np.zeros(2)), [1100, 1200]
            )
            with self.assertRaises(ValueError):
                local_surface(files[:1], 0, 0)(np.array([100.0]), np.zeros(1))

    def test_moments_guard(self):
        from output import moments

        with tempfile.TemporaryDirectory() as root:
            dest = Path(root) / "test.mp4"
            with self.assertRaises(ValueError):
                moments(dest, dest, -1, [])
            dest.touch()
            with self.assertRaises(FileExistsError):
                moments(dest, dest, 0, [])
