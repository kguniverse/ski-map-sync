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
